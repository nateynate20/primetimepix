"""Admin: move a user from one league to another, keeping their join date.

By default this preserves ``joined_at`` and carries the user's picks over, so
their record travels with them (no surprise catch-up losses in the new league).

Examples:
    # Move and keep everything intact (date + picks), removing the old membership:
    python manage.py move_member --user nateynate20 --from "Fish Alums" --to "Heatabockas"

    # Copy into the target instead of moving (keep the source membership too):
    python manage.py move_member --user jdoe --from 2 --to 5 --copy

    # Move the membership only, leaving picks behind:
    python manage.py move_member --user jdoe --from 2 --to 5 --no-picks
"""
from django.core.management.base import BaseCommand, CommandError

from apps.leagues.membership_ops import (
    MembershipError, move_member, resolve_league, resolve_user,
)


class Command(BaseCommand):
    help = 'Move (or copy) a user between leagues, preserving their join date.'

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True, help='Username or email')
        parser.add_argument('--from', dest='from_league', required=True,
                            help='Source league id or name')
        parser.add_argument('--to', dest='to_league', required=True,
                            help='Target league id or name')
        parser.add_argument(
            '--reset-date', action='store_true',
            help="Set the new join date to now instead of preserving the original",
        )
        parser.add_argument(
            '--no-picks', action='store_true',
            help="Don't carry the user's picks into the target league",
        )
        parser.add_argument(
            '--copy', action='store_true',
            help='Keep the source membership/picks (copy instead of move)',
        )
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        try:
            user = resolve_user(opts['user'])
            source = resolve_league(opts['from_league'])
            target = resolve_league(opts['to_league'])
        except MembershipError as e:
            raise CommandError(str(e))

        keep_date = not opts['reset_date']
        with_picks = not opts['no_picks']
        remove_source = not opts['copy']

        if opts['dry_run']:
            self.stdout.write(
                f"[dry-run] Would {'copy' if opts['copy'] else 'move'} "
                f"{user.username}: {source.name} -> {target.name} "
                f"(keep_date={keep_date}, with_picks={with_picks})"
            )
            return

        try:
            summary = move_member(
                user, source, target,
                keep_date=keep_date, with_picks=with_picks,
                remove_source=remove_source,
            )
        except MembershipError as e:
            raise CommandError(str(e))

        action = 'Copied' if opts['copy'] else 'Moved'
        self.stdout.write(self.style.SUCCESS(
            f"{action} {summary['user']}: {summary['from']} -> {summary['to']}"
        ))
        self.stdout.write(
            f"  join date: {summary['joined_at'].isoformat()} "
            f"({'preserved' if keep_date else 'reset to now'})"
        )
        self.stdout.write(
            f"  picks copied: {summary['picks_copied']}"
            + (f", removed from source: {summary['picks_removed']}" if remove_source else "")
        )
