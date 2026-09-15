"""Admin: add a user to a league, even after joining has closed.

Examples:
    # Add a late signup and make missed games count as losses (fair catch-up):
    python manage.py add_member --user nateynate20 --league "Fish Alums" --catch-up

    # Add with no penalty (responsible only from now on):
    python manage.py add_member --user someone@example.com --league 3

    # Pin an exact join date:
    python manage.py add_member --user jdoe --league 3 --joined-at 2026-09-09T20:00:00
"""
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.leagues.membership_ops import (
    MembershipError, add_member, resolve_league, resolve_user,
)


class Command(BaseCommand):
    help = 'Add a user to a league (admin override for late/closed joins).'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True, help='Username or email')
        parser.add_argument('--league', required=True, help='League id or name')
        parser.add_argument(
            '--catch-up', action='store_true',
            help='Backdate join to the season start so missed games count as losses',
        )
        parser.add_argument(
            '--joined-at', default=None,
            help='Explicit join datetime (ISO 8601), overrides --catch-up',
        )
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        try:
            user = resolve_user(opts['user'])
            league = resolve_league(opts['league'])
        except MembershipError as e:
            raise CommandError(str(e))

        joined_at = None
        if opts['joined_at']:
            joined_at = parse_datetime(opts['joined_at'])
            if joined_at is None:
                raise CommandError('Could not parse --joined-at (use ISO 8601).')
            if timezone.is_naive(joined_at):
                joined_at = timezone.make_aware(joined_at)

        if opts['dry_run']:
            from apps.games.utils import current_season_start
            eff = joined_at or (
                (current_season_start() or timezone.now())
                if opts['catch_up'] else timezone.now()
            )
            self.stdout.write(
                f"[dry-run] Would add {user.username} to {league.name} "
                f"with joined_at={eff.isoformat()}"
            )
            return

        _, created, eff = add_member(
            user, league, catch_up=opts['catch_up'], joined_at=joined_at,
        )
        verb = 'Added' if created else 'Updated membership for'
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {user.username} in {league.name} (joined_at={eff.isoformat()})."
        ))
        if opts['catch_up']:
            row = next(
                (r for r in league.get_standings() if r['user'].id == user.id), None,
            )
            if row:
                self.stdout.write(
                    f"  Catch-up applied: {row['losses']} loss(es) for games already played."
                )
