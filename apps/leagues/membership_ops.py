"""Admin operations for league membership: add-late and move-between-leagues.

Centralised here so the management commands and (optionally) the admin actions
share one implementation. Fairness hinges on ``LeagueMembership.joined_at``: the
standings auto-loss rule counts primetime games that locked AFTER a member joined
but which they didn't pick. So:

* Moving a member preserves ``joined_at`` (their responsibility window is intact).
* Adding a late member with ``catch_up=True`` backdates ``joined_at`` to the
  season start, so every already-played primetime game becomes an automatic loss.
"""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from .models import League, LeagueMembership

User = get_user_model()


class MembershipError(Exception):
    """Raised for bad input (unknown user/league, not a member, etc.)."""


def resolve_user(identifier):
    """Find a user by username or email (case-insensitive)."""
    ident = (identifier or '').strip()
    if not ident:
        raise MembershipError('No user given.')
    qs = User.objects.filter(username__iexact=ident)
    if not qs.exists():
        qs = User.objects.filter(email__iexact=ident)
    matches = list(qs[:2])
    if not matches:
        raise MembershipError(f'No user matches "{identifier}".')
    if len(matches) > 1:
        raise MembershipError(f'"{identifier}" matches multiple users; be more specific.')
    return matches[0]


def resolve_league(identifier):
    """Find a league by numeric id, then exact name, then unique partial name."""
    ident = str(identifier or '').strip()
    if not ident:
        raise MembershipError('No league given.')
    if ident.isdigit():
        league = League.objects.filter(pk=int(ident)).first()
        if league:
            return league
    exact = list(League.objects.filter(name__iexact=ident)[:2])
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        raise MembershipError(f'Multiple leagues named "{identifier}"; use the numeric id.')
    partial = list(League.objects.filter(name__icontains=ident)[:2])
    if len(partial) == 1:
        return partial[0]
    if len(partial) > 1:
        raise MembershipError(f'"{identifier}" matches multiple leagues; use the numeric id.')
    raise MembershipError(f'No league matches "{identifier}".')


def _season_start_or_now():
    from apps.games.utils import current_season_start
    return current_season_start() or timezone.now()


@transaction.atomic
def add_member(user, league, *, catch_up=False, joined_at=None):
    """Add ``user`` to ``league`` (admin override — bypasses the join lock).

    ``joined_at`` precedence: explicit value > season start (``catch_up``) > now.
    Returns ``(membership, created, effective_joined_at)``.
    """
    if joined_at is None:
        joined_at = _season_start_or_now() if catch_up else timezone.now()

    membership, created = LeagueMembership.objects.get_or_create(
        user=user, league=league, defaults={'joined_at': joined_at},
    )
    if not created:
        # Existing member: only move the date if the caller explicitly asked
        # (catch_up or an explicit joined_at), never silently.
        if catch_up or joined_at is not None:
            membership.joined_at = joined_at
            membership.save(update_fields=['joined_at'])
    return membership, created, membership.joined_at


@transaction.atomic
def move_member(user, source_league, target_league, *, keep_date=True,
                with_picks=True, remove_source=True):
    """Move ``user`` from ``source_league`` to ``target_league``.

    * ``keep_date`` preserves the source ``joined_at`` on the target membership.
    * ``with_picks`` copies the user's picks into the target league so their
      record travels with them (no spurious catch-up losses in the new league).
    * ``remove_source`` deletes the source membership (and, if moving picks, the
      source picks); set False to copy instead of move.

    Returns a summary dict.
    """
    from apps.picks.models import Pick

    if source_league.id == target_league.id:
        raise MembershipError('Source and target leagues are the same.')

    source_membership = LeagueMembership.objects.filter(
        user=user, league=source_league,
    ).first()
    if source_membership is None:
        raise MembershipError(
            f'{user.username} is not a member of {source_league.name}.'
        )

    joined_at = source_membership.joined_at if keep_date else timezone.now()

    target_membership, created = LeagueMembership.objects.get_or_create(
        user=user, league=target_league, defaults={'joined_at': joined_at},
    )
    if not created and keep_date:
        target_membership.joined_at = joined_at
        target_membership.save(update_fields=['joined_at'])

    picks_copied = 0
    if with_picks:
        for src in Pick.objects.filter(user=user, league=source_league):
            _, made = Pick.objects.get_or_create(
                user=user, game=src.game, league=target_league,
                defaults={
                    'picked_team': src.picked_team,
                    'confidence': src.confidence,
                    'is_correct': src.is_correct,
                    'points': src.points,
                },
            )
            if made:
                picks_copied += 1

    picks_removed = 0
    if remove_source:
        if with_picks:
            picks_removed = Pick.objects.filter(
                user=user, league=source_league,
            ).count()
            Pick.objects.filter(user=user, league=source_league).delete()
        source_membership.delete()

    return {
        'user': user.username,
        'from': source_league.name,
        'to': target_league.name,
        'joined_at': joined_at,
        'target_created': created,
        'picks_copied': picks_copied,
        'picks_removed': picks_removed,
        'source_removed': remove_source,
    }


@transaction.atomic
def copy_picks(user, source_league, target_league, *, remove_source=False,
               overwrite=False, ensure_membership=True):
    """Copy a user's graded picks from one league to another.

    Unlike ``move_member`` this does NOT need a source membership — use it when
    the membership was already moved (e.g. via the admin) but the picks were left
    behind in the old league, so the user's record didn't travel with them.

    * ``overwrite`` updates picks that already exist in the target league.
    * ``remove_source`` deletes the source picks afterwards (a true move).
    * ``ensure_membership`` makes sure the user is a member of the target league
      (otherwise they wouldn't appear in its standings).
    """
    from apps.picks.models import Pick

    if source_league.id == target_league.id:
        raise MembershipError('Source and target leagues are the same.')

    if ensure_membership:
        LeagueMembership.objects.get_or_create(user=user, league=target_league)

    copied = skipped = 0
    for src in Pick.objects.filter(user=user, league=source_league):
        obj, made = Pick.objects.get_or_create(
            user=user, game=src.game, league=target_league,
            defaults={
                'picked_team': src.picked_team,
                'confidence': src.confidence,
                'is_correct': src.is_correct,
                'points': src.points,
            },
        )
        if made:
            copied += 1
        elif overwrite:
            obj.picked_team = src.picked_team
            obj.confidence = src.confidence
            obj.is_correct = src.is_correct
            obj.points = src.points
            obj.save(update_fields=['picked_team', 'confidence', 'is_correct', 'points'])
            copied += 1
        else:
            skipped += 1

    removed = 0
    if remove_source:
        removed = Pick.objects.filter(user=user, league=source_league).count()
        Pick.objects.filter(user=user, league=source_league).delete()

    return {
        'user': user.username,
        'from': source_league.name,
        'to': target_league.name,
        'copied': copied,
        'skipped': skipped,
        'removed': removed,
    }
