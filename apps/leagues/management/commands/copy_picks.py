"""Admin: copy a user's picks (and their record) from one league to another.

Use this when a member was already moved between leagues (e.g. via the Django
admin) but their picks stayed behind, so the new league shows them at 0-0. Copies
the graded picks over so their record travels with them.

Examples:
    # Bring a moved user's record into the active league:
    python manage.py copy_picks --user nateynate20 --from "Old Solo League" --to "Fish Alums"

    # True move: copy then delete the picks from the old league:
    python manage.py copy_picks --user nateynate20 --from 4 --to 2 --remove-source

    # Refresh existing target picks too (e.g. regrade fixes):
    python manage.py copy_picks --user nateynate20 --from 4 --to 2 --overwrite
"""
from django.core.management.base import BaseCommand, CommandError

from apps.leagues.membership_ops import (
    MembershipError, copy_picks, resolve_league, resolve_user,
)


class Command(BaseCommand):
    help = "Copy a user's picks (record) from one league to another."

    def add_arguments(self, parser):
        parser.add_argument('--user', required=True, help='Username or email')
        parser.add_argument('--from', dest='from_league', required=True,
                            help='Source league id or name')
        parser.add_argument('--to', dest='to_league', required=True,
                            help='Target league id or name')
        parser.add_argument('--overwrite', action='store_true',
                            help='Update picks that already exist in the target league')
        parser.add_argument('--remove-source', action='store_true',
                            help='Delete the source picks after copying (true move)')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        try:
            user = resolve_user(opts['user'])
            source = resolve_league(opts['from_league'])
            target = resolve_league(opts['to_league'])
        except MembershipError as e:
            raise CommandError(str(e))

        if opts['dry_run']:
            from apps.picks.models import Pick
            n = Pick.objects.filter(user=user, league=source).count()
            self.stdout.write(
                f"[dry-run] Would copy {n} pick(s) for {user.username}: "
                f"{source.name} -> {target.name}"
                + (' (and remove source)' if opts['remove_source'] else '')
            )
            return

        try:
            summary = copy_picks(
                user, source, target,
                overwrite=opts['overwrite'], remove_source=opts['remove_source'],
            )
        except MembershipError as e:
            raise CommandError(str(e))

        self.stdout.write(self.style.SUCCESS(
            f"Copied {summary['copied']} pick(s) for {summary['user']}: "
            f"{summary['from']} -> {summary['to']}"
        ))
        if summary['skipped']:
            self.stdout.write(
                f"  skipped {summary['skipped']} already-present pick(s) "
                f"(use --overwrite to refresh them)"
            )
        if summary['removed']:
            self.stdout.write(f"  removed {summary['removed']} source pick(s)")
