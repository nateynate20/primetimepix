from datetime import datetime, timedelta

import pytest
import pytz
from django.test import Client
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.users.models import Profile
from apps.games.models import Game
from apps.games.utils import season_has_started
from apps.leagues.models import League, LeagueMembership, LeagueJoinRequest
from apps.leagues.admin import LeagueAdminForm

User = get_user_model()


def make_user(username, team_name):
    u = User.objects.create_user(
        username=username, password='testpass123', email=f'{username}@test.com'
    )
    Profile.objects.get_or_create(user=u, defaults={'team_name': team_name})
    return u


@pytest.fixture
def co_commissioner(db, league):
    """A member of `league` who has been made a co-commissioner."""
    cc = make_user('cochief', 'CoTeam')
    LeagueMembership.objects.get_or_create(user=cc, league=league)
    league.co_commissioners.add(cc)
    return cc


@pytest.fixture
def plain_member(db, league):
    """A member of `league` with no special role."""
    m = make_user('plainmember', 'PlainTeam')
    LeagueMembership.objects.get_or_create(user=m, league=league)
    return m


@pytest.fixture
def outsider(db):
    """A user who is not part of the league at all."""
    return make_user('outsider', 'OutTeam')


# ---------------------------------------------------------------------------
# Model helpers
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestLeagueCommissionerHelpers:
    def test_is_commissioner_true_for_primary(self, league):
        assert league.is_commissioner(league.commissioner) is True

    def test_is_commissioner_true_for_co(self, league, co_commissioner):
        assert league.is_commissioner(co_commissioner) is True

    def test_is_commissioner_false_for_member(self, league, plain_member):
        assert league.is_commissioner(plain_member) is False

    def test_all_commissioners_includes_both(self, league, co_commissioner):
        names = {u.username for u in league.all_commissioners()}
        assert names == {league.commissioner.username, 'cochief'}

    def test_regenerate_invite_changes_code(self, league):
        old = league.invite_code
        new = league.regenerate_invite_code()
        assert new != old
        league.refresh_from_db()
        assert league.invite_code == new

    def test_leagues_have_unique_invite_codes(self, league):
        other = League.objects.create(
            name='Another League', commissioner=league.commissioner,
            sport='NFL', is_approved=True,
        )
        assert other.invite_code != league.invite_code


# ---------------------------------------------------------------------------
# Manage League page access control
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestManageLeagueAccess:
    def test_primary_commissioner_can_open(self, league):
        client = Client()
        client.force_login(league.commissioner)
        response = client.get(reverse('manage_league', args=[league.id]))
        assert response.status_code == 200

    def test_co_commissioner_can_open(self, league, co_commissioner):
        client = Client()
        client.force_login(co_commissioner)
        response = client.get(reverse('manage_league', args=[league.id]))
        assert response.status_code == 200

    def test_plain_member_blocked(self, league, plain_member):
        client = Client()
        client.force_login(plain_member)
        response = client.get(reverse('manage_league', args=[league.id]))
        assert response.status_code == 404

    def test_outsider_blocked(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('manage_league', args=[league.id]))
        assert response.status_code == 404

    def test_anonymous_redirected_to_login(self, league):
        client = Client()
        response = client.get(reverse('manage_league', args=[league.id]))
        assert response.status_code == 302
        assert '/login' in response.url or '/users/login' in response.url


# ---------------------------------------------------------------------------
# Editing league details
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestEditLeague:
    def test_co_commissioner_can_edit(self, league, co_commissioner):
        client = Client()
        client.force_login(co_commissioner)
        response = client.post(reverse('manage_league', args=[league.id]), {
            'name': 'Renamed League',
            'description': 'Updated by co-commissioner',
        })
        assert response.status_code == 302
        league.refresh_from_db()
        assert league.name == 'Renamed League'
        assert league.description == 'Updated by co-commissioner'

    def test_member_cannot_edit(self, league, plain_member):
        client = Client()
        client.force_login(plain_member)
        response = client.post(reverse('manage_league', args=[league.id]), {
            'name': 'Hacked Name',
            'description': 'nope',
        })
        assert response.status_code == 404
        league.refresh_from_db()
        assert league.name != 'Hacked Name'


# ---------------------------------------------------------------------------
# Invite links
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestInviteLinks:
    def test_landing_page_shows_league(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 200
        assert league.name.encode() in response.content
        # GET is a preview only — it must not join the user.
        assert not LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_authenticated_user_joins_on_post(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.post(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 302
        assert LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_returning_from_signup_auto_joins(self, league, outsider):
        """After signup the user lands back here authenticated with ?join=1, and
        must be added to the league without having to click Join a second time."""
        client = Client()
        client.force_login(outsider)
        response = client.get(
            reverse('join_via_invite', args=[league.join_code]), {'join': '1'}
        )
        assert response.status_code == 302
        assert response.url == reverse('league_detail', args=[league.id])
        assert LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_anonymous_post_carries_join_flag_into_signup(self, league):
        """The signup redirect must preserve the join intent so registration
        flows straight into membership."""
        client = Client()
        response = client.post(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 302
        assert reverse('signup') in response.url
        # next=...%3Fjoin%3D1  (URL-encoded "?join=1")
        assert 'join%3D1' in response.url

    def test_join_code_lookup_is_case_insensitive(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(
            reverse('join_via_invite', args=[league.join_code.lower()])
        )
        assert response.status_code == 200

    def test_anonymous_sees_landing_page(self, league):
        client = Client()
        response = client.get(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 200
        assert reverse('signup').encode() in response.content

    def test_anonymous_post_routed_to_signup(self, league):
        client = Client()
        response = client.post(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 302
        assert reverse('signup') in response.url
        assert 'next=' in response.url

    def test_old_uuid_link_redirects_to_short_link(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('invite_redirect', args=[league.invite_code]))
        assert response.status_code == 302
        assert league.join_code in response.url

    def test_regenerate_invalidates_old_link(self, league, outsider):
        old_code = league.join_code
        client = Client()
        client.force_login(league.commissioner)
        response = client.post(reverse('regenerate_invite', args=[league.id]))
        assert response.status_code == 302
        league.refresh_from_db()
        assert league.join_code != old_code

        # Old link no longer resolves to any league.
        other = Client()
        other.force_login(outsider)
        stale = other.get(reverse('join_via_invite', args=[old_code]))
        assert stale.status_code == 404

    def test_member_cannot_regenerate(self, league, plain_member):
        client = Client()
        client.force_login(plain_member)
        response = client.post(reverse('regenerate_invite', args=[league.id]))
        assert response.status_code == 404


@pytest.mark.django_db
class TestJoinCodes:
    def test_join_code_autogenerated_and_unambiguous(self, league):
        assert league.join_code
        assert len(league.join_code) == 8
        # No ambiguous characters.
        assert not (set(league.join_code) & set('O0I1'))

    def test_join_codes_are_unique(self, league):
        other = League.objects.create(
            name='Second League', commissioner=league.commissioner,
            sport='NFL', is_approved=True,
        )
        assert other.join_code != league.join_code

    def test_commissioner_sets_custom_code(self, league):
        client = Client()
        client.force_login(league.commissioner)
        response = client.post(reverse('manage_league', args=[league.id]), {
            'name': league.name,
            'description': '',
            'join_code': 'chiefs24',
        })
        assert response.status_code == 302
        league.refresh_from_db()
        assert league.join_code == 'CHIEFS24'  # normalized to uppercase

    def test_duplicate_custom_code_rejected(self, league):
        taken = League.objects.create(
            name='Taken League', commissioner=league.commissioner,
            sport='NFL', is_approved=True, join_code='SHARED1',
        )
        client = Client()
        client.force_login(league.commissioner)
        response = client.post(reverse('manage_league', args=[league.id]), {
            'name': league.name,
            'description': '',
            'join_code': 'SHARED1',
        })
        assert response.status_code == 200  # re-renders with error
        league.refresh_from_db()
        assert league.join_code != 'SHARED1'

    def test_invalid_custom_code_rejected(self, league):
        client = Client()
        client.force_login(league.commissioner)
        response = client.post(reverse('manage_league', args=[league.id]), {
            'name': league.name,
            'description': '',
            'join_code': 'bad code!',  # spaces + punctuation not allowed
        })
        assert response.status_code == 200
        league.refresh_from_db()
        assert league.join_code != 'BAD CODE!'


# ---------------------------------------------------------------------------
# Removing members
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestRemoveMember:
    def test_co_commissioner_removes_member(self, league, co_commissioner, plain_member):
        client = Client()
        client.force_login(co_commissioner)
        response = client.post(
            reverse('remove_member', args=[league.id, plain_member.id])
        )
        assert response.status_code == 302
        assert not LeagueMembership.objects.filter(
            user=plain_member, league=league
        ).exists()

    def test_cannot_remove_primary_commissioner(self, league, co_commissioner):
        client = Client()
        client.force_login(co_commissioner)
        response = client.post(
            reverse('remove_member', args=[league.id, league.commissioner.id])
        )
        assert response.status_code == 302
        assert LeagueMembership.objects.filter(
            user=league.commissioner, league=league
        ).exists()

    def test_removing_member_revokes_co_commissioner(self, league, co_commissioner):
        client = Client()
        client.force_login(league.commissioner)
        client.post(reverse('remove_member', args=[league.id, co_commissioner.id]))
        league.refresh_from_db()
        assert not league.co_commissioners.filter(id=co_commissioner.id).exists()

    def test_member_cannot_remove_others(self, league, plain_member):
        other = make_user('another', 'AnotherTeam')
        LeagueMembership.objects.create(user=other, league=league)
        client = Client()
        client.force_login(plain_member)
        response = client.post(reverse('remove_member', args=[league.id, other.id]))
        assert response.status_code == 404
        assert LeagueMembership.objects.filter(user=other, league=league).exists()


# ---------------------------------------------------------------------------
# Join request approval by co-commissioner
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestCoCommissionerApprovesRequests:
    def test_co_commissioner_can_approve(self, league, co_commissioner, outsider):
        join_request = LeagueJoinRequest.objects.create(user=outsider, league=league)
        client = Client()
        client.force_login(co_commissioner)
        response = client.post(reverse('approve_join_request', args=[join_request.id]))
        assert response.status_code == 302
        assert LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_member_cannot_approve(self, league, plain_member, outsider):
        join_request = LeagueJoinRequest.objects.create(user=outsider, league=league)
        client = Client()
        client.force_login(plain_member)
        response = client.post(reverse('approve_join_request', args=[join_request.id]))
        assert response.status_code == 404
        assert not LeagueMembership.objects.filter(user=outsider, league=league).exists()


# ---------------------------------------------------------------------------
# Admin "members only" validation
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestAdminCoCommissionerValidation:
    def _base_data(self, league, co_ids):
        return {
            'name': league.name,
            'commissioner': league.commissioner_id,
            'sport': league.sport,
            'description': league.description or '',
            'co_commissioners': co_ids,
        }

    def test_member_can_be_co_commissioner(self, league, plain_member):
        form = LeagueAdminForm(
            data=self._base_data(league, [plain_member.id]), instance=league
        )
        assert form.is_valid(), form.errors

    def test_non_member_rejected(self, league, outsider):
        form = LeagueAdminForm(
            data=self._base_data(league, [outsider.id]), instance=league
        )
        assert not form.is_valid()
        assert 'co_commissioners' in form.errors


# ---------------------------------------------------------------------------
# My Leagues page shows the Manage shortcut for commissioners
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestMyLeaguesManageLink:
    def test_primary_commissioner_sees_manage_link(self, league):
        client = Client()
        client.force_login(league.commissioner)
        response = client.get(reverse('my_leagues'))
        assert response.status_code == 200
        assert reverse('manage_league', args=[league.id]).encode() in response.content

    def test_co_commissioner_sees_manage_link(self, league, co_commissioner):
        client = Client()
        client.force_login(co_commissioner)
        response = client.get(reverse('my_leagues'))
        assert response.status_code == 200
        assert reverse('manage_league', args=[league.id]).encode() in response.content

    def test_plain_member_does_not_see_manage_link(self, league, plain_member):
        client = Client()
        client.force_login(plain_member)
        response = client.get(reverse('my_leagues'))
        assert response.status_code == 200
        assert reverse('manage_league', args=[league.id]).encode() not in response.content


# ---------------------------------------------------------------------------
# Auth flow: `next` is honored (and open-redirects are blocked)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestNextRedirects:
    def test_login_honors_safe_next(self, user):
        client = Client()
        response = client.post(reverse('login') + '?next=/leagues/', {
            'username': 'testplayer',
            'password': 'testpass123',
            'next': '/leagues/',
        })
        assert response.status_code == 302
        assert response.url == '/leagues/'

    def test_login_ignores_unsafe_next(self, user):
        client = Client()
        response = client.post(reverse('login'), {
            'username': 'testplayer',
            'password': 'testpass123',
            'next': 'https://evil.example.com/',
        })
        assert response.status_code == 302
        assert 'evil.example.com' not in response.url

    def test_signup_honors_safe_next(self):
        client = Client()
        response = client.post(reverse('signup'), {
            'username': 'invitee',
            'email': 'invitee@test.com',
            'team_name': 'InviteeTeam',
            'password1': 'strongpass123!',
            'password2': 'strongpass123!',
            'next': '/leagues/',
        })
        assert response.status_code == 302
        assert response.url == '/leagues/'


# ---------------------------------------------------------------------------
# Joining closes once the season starts (no late entry after kickoff)
# ---------------------------------------------------------------------------
@pytest.mark.django_db
class TestSeasonStartLocksJoining:
    def _past_game(self):
        return Game.objects.create(
            game_id='lock_started_1', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(hours=1),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            status='in_progress',
        )

    def _future_game(self):
        return Game.objects.create(
            game_id='lock_future_1', season=2026, week=1, game_type='regular',
            start_time=timezone.now() + timedelta(days=3),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            status='scheduled',
        )

    def test_season_not_started_without_games(self, db):
        assert season_has_started() is False

    def test_season_not_started_with_only_future_games(self, db):
        self._future_game()
        assert season_has_started() is False

    def test_season_started_once_a_game_has_kicked_off(self, db):
        self._future_game()
        self._past_game()
        assert season_has_started() is True

    def test_invite_join_blocked_after_kickoff(self, league, outsider):
        self._past_game()
        client = Client()
        client.force_login(outsider)
        response = client.post(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 302
        assert not LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_invite_join_allowed_before_kickoff(self, league, outsider):
        self._future_game()
        client = Client()
        client.force_login(outsider)
        response = client.post(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 302
        assert LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_instant_join_blocked_after_kickoff(self, league, outsider):
        self._past_game()
        client = Client()
        client.force_login(outsider)
        response = client.post(reverse('join_league_instant', args=[league.id]))
        assert response.status_code == 302
        assert not LeagueMembership.objects.filter(user=outsider, league=league).exists()

    def test_existing_member_can_still_open_league_after_kickoff(self, league, plain_member):
        self._past_game()
        client = Client()
        client.force_login(plain_member)
        response = client.get(reverse('league_detail', args=[league.id]))
        assert response.status_code == 200

    def test_landing_page_shows_locked_state(self, league, outsider):
        self._past_game()
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('join_via_invite', args=[league.join_code]))
        assert response.status_code == 200
        assert b'Joining Closed' in response.content

    def test_share_uses_public_standings_link(self, league):
        # The Share button now points at the public standings page (viewable
        # even when joining is locked), so its code appears in the payload.
        self._future_game()
        client = Client()
        client.force_login(league.commissioner)  # commissioner is a member
        response = client.get(reverse('league_detail', args=[league.id]))
        assert response.status_code == 200
        assert reverse('public_standings', args=[league.join_code]).encode() in response.content

    def test_public_standings_hides_join_cta_when_locked(self, league):
        # Once the season starts, the public page swaps the "Join" CTA for a
        # closed message — but the standings stay viewable.
        self._past_game()
        response = Client().get(reverse('public_standings', args=[league.join_code]))
        assert response.status_code == 200
        assert b'Joining is closed' in response.content
        assert reverse('join_via_invite', args=[league.join_code]).encode() not in response.content


@pytest.mark.django_db
class TestLeagueCreateGate:
    """Instant creation is staff-only; everyone else is routed through the
    approval request flow — no matter how they reach /leagues/create/."""

    def test_non_staff_get_redirects_to_request_flow(self):
        member = make_user('gate_member', 'GateTeam')
        client = Client()
        client.force_login(member)
        response = client.get(reverse('create_league'))
        assert response.status_code == 302
        assert reverse('league_create_request') in response.url

    def test_non_staff_post_cannot_create_league(self):
        member = make_user('gate_sneaky', 'SneakyTeam')
        client = Client()
        client.force_login(member)
        response = client.post(reverse('create_league'), {
            'name': 'Backdoor League', 'sport': 'NFL',
        })
        assert response.status_code == 302
        assert not League.objects.filter(name='Backdoor League').exists()

    def test_staff_can_reach_instant_create(self):
        boss = make_user('gate_boss', 'BossTeam')
        boss.is_staff = True
        boss.save()
        client = Client()
        client.force_login(boss)
        response = client.get(reverse('create_league'))
        assert response.status_code == 200


@pytest.mark.django_db
class TestLeaguePreviewForNonMembers:
    """Non-members get a real preview + join/request CTA instead of a blank
    redirect — the fix for 'when the league is private you can't see anything'."""

    def test_non_member_sees_public_league_preview(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('league_detail', args=[league.id]))
        assert response.status_code == 200
        assert league.name.encode() in response.content
        assert b'Join League' in response.content

    def test_non_member_sees_private_league_preview_with_request_cta(self, outsider, user):
        private = League.objects.create(
            name='Secret League', commissioner=user, sport='NFL',
            is_private=True, is_approved=True,
        )
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('league_detail', args=[private.id]))
        assert response.status_code == 200
        assert b'Request to Join' in response.content

    def test_pending_request_shows_pending_state(self, outsider, user):
        private = League.objects.create(
            name='Pending League', commissioner=user, sport='NFL',
            is_private=True, is_approved=True,
        )
        LeagueJoinRequest.objects.create(user=outsider, league=private, approved=False)
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('league_detail', args=[private.id]))
        assert response.status_code == 200
        assert b'Request Pending' in response.content

    def test_member_still_sees_standings_not_preview(self, league):
        client = Client()
        client.force_login(league.commissioner)  # commissioner is a member
        response = client.get(reverse('league_detail', args=[league.id]))
        assert response.status_code == 200
        assert b'Request to Join' not in response.content


@pytest.mark.django_db
class TestPrivateLeagueDiscovery:
    """Private leagues are now visible (as 'request to join') on the join page,
    where they used to be filtered out entirely."""

    def test_join_page_lists_private_leagues(self, outsider, user):
        private = League.objects.create(
            name='Hidden Squad', commissioner=user, sport='NFL',
            is_private=True, is_approved=True,
        )
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('league_detail_no_id'))
        assert response.status_code == 200
        assert b'Hidden Squad' in response.content
        assert b'Request to Join' in response.content


@pytest.mark.django_db
class TestPublicStandings:
    """No-login, read-only standings page keyed by the league's invite code."""

    def test_anonymous_can_view(self, league):
        response = Client().get(reverse('public_standings', args=[league.join_code]))
        assert response.status_code == 200
        assert league.name.encode() in response.content

    def test_lowercase_code_resolves(self, league):
        response = Client().get(reverse('public_standings', args=[league.join_code.lower()]))
        assert response.status_code == 200

    def test_invalid_code_is_404(self):
        response = Client().get(reverse('public_standings', args=['NOSUCHCODE']))
        assert response.status_code == 404

    def test_non_member_sees_join_cta(self, league, outsider):
        client = Client()
        client.force_login(outsider)
        response = client.get(reverse('public_standings', args=[league.join_code]))
        assert response.status_code == 200
        assert b'Join' in response.content

    def test_member_sees_dashboard_cta(self, league):
        client = Client()
        client.force_login(league.commissioner)  # commissioner is a member
        response = client.get(reverse('public_standings', args=[league.join_code]))
        assert response.status_code == 200
        assert b'Open in your dashboard' in response.content


@pytest.mark.django_db
class TestMemberCountAccuracy:
    """Regression: league list/join pages must report the real member count.

    The old `filter(members=request.user).annotate(Count('members'))` reused the
    restricted join and reported 1 member per league; the co-commissioner
    variant instead inflated it via a cartesian join. Both are now fixed.
    """

    def _three_member_league(self, commissioner):
        league = League.objects.create(
            name='Count League', commissioner=commissioner, sport='NFL',
            is_approved=True,
        )
        # Commissioner is auto-added by signal; add two more → 3 total.
        LeagueMembership.objects.get_or_create(user=make_user('countm2', 'C2'), league=league)
        LeagueMembership.objects.get_or_create(user=make_user('countm3', 'C3'), league=league)
        return league

    def test_select_league_reports_true_count(self, user):
        league = self._three_member_league(user)
        assert league.members.count() == 3
        client = Client()
        client.force_login(user)
        response = client.get(reverse('league_detail_no_id'))
        assert response.status_code == 200
        row = next(l for l in response.context['leagues'] if l.id == league.id)
        assert row.member_count == 3

    def test_my_leagues_member_list_true_count(self, user):
        league = self._three_member_league(user)
        client = Client()
        client.force_login(user)
        response = client.get(reverse('my_leagues'))
        assert response.status_code == 200
        row = next(l for l in response.context['member_leagues'] if l.id == league.id)
        assert row.member_count == 3

    def test_my_leagues_commissioner_count_not_inflated_by_cocommish(self, user):
        league = self._three_member_league(user)
        # Promote an existing member to co-commissioner: the extra M2M join must
        # NOT multiply the members count.
        cc = make_user('countcc', 'CC')
        LeagueMembership.objects.get_or_create(user=cc, league=league)  # now 4 members
        league.co_commissioners.add(cc)
        client = Client()
        client.force_login(user)
        response = client.get(reverse('my_leagues'))
        row = next(l for l in response.context['commissioner_leagues'] if l.id == league.id)
        assert row.member_count == 4


@pytest.mark.django_db
class TestMembershipOps:
    """Admin add-late / move-between-leagues, wired to the standings auto-loss
    rule via joined_at."""

    @pytest.fixture(autouse=True)
    def _all_primetime(self, monkeypatch):
        monkeypatch.setattr(Game, 'is_primetime', property(lambda self: True))

    def _played_games(self, n=2):
        games = []
        for i in range(n):
            games.append(Game.objects.create(
                game_id=f'played_{i}', season=2026, week=1, game_type='regular',
                start_time=timezone.now() - timedelta(days=3, hours=i),
                home_team='Kansas City Chiefs', away_team='Buffalo Bills',
                home_score=27, away_score=24, status='final',
            ))
        return games

    # --- add_member -------------------------------------------------------
    def test_add_late_member_with_catch_up_takes_losses(self, league):
        from apps.leagues.membership_ops import add_member
        self._played_games(2)  # two primetime games already finished
        late = make_user('latejoiner', 'LateTeam')

        membership, created, joined = add_member(late, league, catch_up=True)
        assert created is True
        rows = {r['user'].id: r for r in league.get_standings()}
        # No picks for two already-played games -> two automatic losses.
        assert rows[late.id]['losses'] == 2
        assert rows[late.id]['missed'] == 2

    def test_add_member_without_catch_up_has_no_penalty(self, league):
        from apps.leagues.membership_ops import add_member
        self._played_games(2)
        late = make_user('nopenalty', 'NoPenalty')

        add_member(late, league)  # joined_at defaults to now
        rows = {r['user'].id: r for r in league.get_standings()}
        assert rows[late.id]['losses'] == 0
        assert rows[late.id]['missed'] == 0

    def test_add_member_command_catch_up(self, league):
        from django.core.management import call_command
        from io import StringIO
        self._played_games(1)
        make_user('cmduser', 'CmdTeam')
        out = StringIO()
        call_command('add_member', '--user', 'cmduser', '--league', str(league.id),
                     '--catch-up', stdout=out)
        assert 'Added cmduser' in out.getvalue()
        assert LeagueMembership.objects.filter(user__username='cmduser', league=league).exists()

    # --- move_member ------------------------------------------------------
    def test_move_preserves_join_date_and_carries_picks(self, league):
        from apps.leagues.membership_ops import move_member
        from apps.picks.models import Pick
        source = league
        target = League.objects.create(name='Destination', commissioner=make_user('destcomm', 'D'),
                                       sport='NFL', is_approved=True)
        mover = make_user('mover', 'MoveTeam')
        # Joined the source a week ago; give them a graded pick there.
        m = LeagueMembership.objects.create(user=mover, league=source)
        original_join = timezone.now() - timedelta(days=7)
        LeagueMembership.objects.filter(pk=m.pk).update(joined_at=original_join)
        game = self._played_games(1)[0]
        Pick.objects.create(user=mover, game=game, league=source,
                            picked_team='Kansas City Chiefs', is_correct=True, points=1)

        summary = move_member(mover, source, target)

        # Membership moved with the SAME join date; source removed.
        assert not LeagueMembership.objects.filter(user=mover, league=source).exists()
        tm = LeagueMembership.objects.get(user=mover, league=target)
        assert abs((tm.joined_at - original_join).total_seconds()) < 1
        # Pick travelled to the target; source pick removed.
        assert Pick.objects.filter(user=mover, game=game, league=target).exists()
        assert not Pick.objects.filter(user=mover, game=game, league=source).exists()
        assert summary['picks_copied'] == 1

    def test_copy_keeps_source(self, league):
        from apps.leagues.membership_ops import move_member
        target = League.objects.create(name='CopyDest', commissioner=make_user('cpc', 'C'),
                                       sport='NFL', is_approved=True)
        mover = make_user('copier', 'CopyTeam')
        LeagueMembership.objects.create(user=mover, league=league)

        move_member(mover, league, target, remove_source=False)
        assert LeagueMembership.objects.filter(user=mover, league=league).exists()
        assert LeagueMembership.objects.filter(user=mover, league=target).exists()

    def test_copy_picks_carries_record_for_already_moved_user(self, league):
        """When a member was moved via admin (membership only), copy_picks brings
        their graded record into the new league so they aren't stuck at 0-0."""
        from apps.leagues.membership_ops import copy_picks
        from apps.picks.models import Pick
        old = League.objects.create(name='Solo Ghost Town', commissioner=make_user('sgc', 'S'),
                                    sport='NFL', is_approved=True)
        active = league  # the busy league they were moved into
        user = make_user('carryover', 'CarryTeam')
        # They only ever had a membership + picks in the old league.
        LeagueMembership.objects.create(user=user, league=old)
        game = self._played_games(1)[0]
        Pick.objects.create(user=user, game=game, league=old,
                            picked_team='Kansas City Chiefs', is_correct=True, points=1)
        # Admin already moved just the membership into the active league:
        LeagueMembership.objects.create(user=user, league=active)

        summary = copy_picks(user, old, active)
        assert summary['copied'] == 1
        # Record now shows in the active league's standings.
        rows = {r['user'].id: r for r in active.get_standings()}
        assert rows[user.id]['wins'] == 1
        assert Pick.objects.filter(user=user, game=game, league=active).exists()

    def test_resolvers_and_errors(self, league):
        from apps.leagues.membership_ops import (
            MembershipError, resolve_user, resolve_league, move_member,
        )
        u = make_user('resolveme', 'R')
        assert resolve_user('RESOLVEME') == u          # case-insensitive username
        assert resolve_user('resolveme@test.com') == u  # by email
        assert resolve_league(str(league.id)) == league
        with pytest.raises(MembershipError):
            resolve_user('ghost')
        with pytest.raises(MembershipError):
            # Not a member of the source league.
            move_member(u, league, League.objects.create(
                name='X', commissioner=make_user('xc', 'X'), sport='NFL', is_approved=True))


@pytest.mark.django_db
class TestPerGamePicksShare:
    """Each game can be shared on its own: a public, login-free page + dedicated
    OG card showing just that matchup's picks (great for a group chat)."""

    @pytest.fixture(autouse=True)
    def _all_primetime(self, monkeypatch):
        monkeypatch.setattr(Game, 'is_primetime', property(lambda self: True))

    def _game_with_picks(self, league):
        game = Game.objects.create(
            game_id='share_g1', season=2026, week=3, game_type='regular',
            start_time=timezone.now() + timedelta(days=2),
            home_team='Philadelphia Eagles', away_team='Dallas Cowboys',
            status='scheduled',
        )
        from apps.picks.models import Pick
        LeagueMembership.objects.get_or_create(user=league.commissioner, league=league)
        Pick.objects.create(user=league.commissioner, game=game, league=league,
                            picked_team='Dallas Cowboys')
        member = make_user('gsharer', 'GShare')
        LeagueMembership.objects.get_or_create(user=member, league=league)
        Pick.objects.create(user=member, game=game, league=league,
                            picked_team='Philadelphia Eagles')
        return game, member

    def test_public_game_picks_shows_both_sides(self, league):
        game, member = self._game_with_picks(league)
        body = Client().get(
            reverse('public_game_picks', args=[league.join_code, game.id])
        ).content.decode()
        # Matchup + who took each side, no login required.
        assert 'Cowboys' in body and 'Eagles' in body
        assert league.commissioner.username in body   # took Cowboys
        assert 'gsharer' in body                       # took Eagles
        # Card points at the dedicated per-game OG image.
        assert reverse('og_game_picks_image', args=[league.join_code, game.id]) in body

    def test_og_game_image_is_png(self, league):
        game, _ = self._game_with_picks(league)
        resp = Client().get(reverse('og_game_picks_image', args=[league.join_code, game.id]))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'image/png'
        assert resp.content[:8] == b'\x89PNG\r\n\x1a\n'
        assert 'max-age' in resp.get('Cache-Control', '')

    def test_group_board_has_per_game_share_links(self, league):
        game, member = self._game_with_picks(league)
        client = Client()
        client.force_login(member)
        body = client.get(reverse('league_picks', args=[league.id]) + '?week=3').content.decode()
        # Each game column carries a share button targeting its own public page.
        assert 'game-share-btn' in body
        assert reverse('public_game_picks', args=[league.join_code, game.id]) in body

    def test_invalid_game_is_404(self, league):
        resp = Client().get(reverse('public_game_picks', args=[league.join_code, 999999]))
        assert resp.status_code == 404


@pytest.mark.django_db
class TestOgStandingsImage:
    """The dynamic OG share image renders a PNG for anyone (no login), so link
    crawlers can fetch it, and the public standings page points its card at it."""

    def test_returns_png_for_valid_league(self, league):
        resp = Client().get(reverse('og_standings_image', args=[league.join_code]))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'image/png'
        assert resp.content[:8] == b'\x89PNG\r\n\x1a\n'
        assert 'max-age' in resp.get('Cache-Control', '')

    def test_lowercase_code_resolves(self, league):
        resp = Client().get(reverse('og_standings_image', args=[league.join_code.lower()]))
        assert resp.status_code == 200
        assert resp['Content-Type'] == 'image/png'

    def test_invalid_code_is_404(self):
        resp = Client().get('/og/standings/NOPE12.png')
        assert resp.status_code == 404

    def test_public_standings_card_points_at_dynamic_image(self, league):
        body = Client().get(reverse('public_standings', args=[league.join_code])).content.decode()
        img_path = reverse('og_standings_image', args=[league.join_code])
        assert img_path in body  # og:image + twitter:image reference the card


@pytest.mark.django_db
class TestAutomaticLossForMissedPicks:
    """Missing the pick deadline is an automatic loss: a locked primetime game a
    member didn't pick counts against them — but only for games that locked
    after they joined the league."""

    @pytest.fixture(autouse=True)
    def _all_primetime(self, monkeypatch):
        monkeypatch.setattr(Game, 'is_primetime', property(lambda self: True))

    def _join_at(self, user, league, when):
        m, _ = LeagueMembership.objects.get_or_create(user=user, league=league)
        LeagueMembership.objects.filter(pk=m.pk).update(joined_at=when)
        return m

    def test_missed_locked_game_counts_as_loss(self, league):
        from apps.picks.models import Pick
        picker = league.commissioner
        skipper = make_user('skipper', 'SkipTeam')
        # Skipper was in the league a week before kickoff.
        self._join_at(skipper, league, timezone.now() - timedelta(days=7))

        game = Game.objects.create(
            game_id='miss_1', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(hours=3),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            home_score=27, away_score=24, status='final',
        )
        p = Pick.objects.create(user=picker, game=game, league=league, picked_team='Kansas City Chiefs')
        p.calculate_result()

        rows = {r['user'].id: r for r in league.get_standings()}
        # Skipper never picked a game that already kicked off -> automatic loss.
        assert rows[skipper.id]['missed'] == 1
        assert rows[skipper.id]['losses'] == 1
        assert rows[skipper.id]['record'] == '0-1'
        assert rows[skipper.id]['accuracy'] == 0
        # Picker picked correctly and has no misses.
        assert rows[picker.id]['wins'] == 1
        assert rows[picker.id]['missed'] == 0

    def test_open_game_not_yet_locked_is_not_a_loss(self, league):
        skipper = make_user('skipper2', 'Skip2')
        self._join_at(skipper, league, timezone.now() - timedelta(days=7))
        Game.objects.create(
            game_id='future_1', season=2026, week=2, game_type='regular',
            start_time=timezone.now() + timedelta(days=1),  # hasn't locked
            home_team='Philadelphia Eagles', away_team='Dallas Cowboys',
            status='scheduled',
        )
        rows = {r['user'].id: r for r in league.get_standings()}
        assert rows[skipper.id]['missed'] == 0
        assert rows[skipper.id]['losses'] == 0

    def test_no_penalty_for_games_that_locked_before_joining(self, league):
        # Game already kicked off two days ago...
        Game.objects.create(
            game_id='pre_join', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(days=2),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            home_score=27, away_score=24, status='final',
        )
        # ...but this member only joins now (after it locked).
        latecomer = make_user('latecomer', 'LateTeam')
        self._join_at(latecomer, league, timezone.now())
        rows = {r['user'].id: r for r in league.get_standings()}
        assert rows[latecomer.id]['missed'] == 0
        assert rows[latecomer.id]['losses'] == 0


@pytest.mark.django_db
class TestFlexedGames:
    """When the NFL flexes a game out of primetime, picks already made on it
    are void; the game flexed into the slot counts (including misses)."""

    def test_pick_on_flexed_out_game_is_void(self, league):
        from apps.picks.models import Pick
        eastern = pytz.timezone('US/Eastern')
        picker = league.commissioner
        LeagueMembership.objects.filter(user=picker, league=league).update(
            joined_at=timezone.now() - timedelta(days=60)
        )
        # Was Sunday night when picked; flexed to a Sunday 4:25 PM ET kickoff.
        flexed_out = Game.objects.create(
            game_id='flex_out', season=2026, week=12, game_type='regular',
            start_time=eastern.localize(datetime(2026, 11, 29, 16, 25)),
            home_team='Los Angeles Chargers', away_team='New England Patriots',
            home_score=17, away_score=24, status='final',
        )
        # Flexed into the Sunday night slot after the pick was made.
        Game.objects.create(
            game_id='flex_in', season=2026, week=12, game_type='regular',
            start_time=eastern.localize(datetime(2026, 11, 29, 20, 20)),
            home_team='Cleveland Browns', away_team='Las Vegas Raiders',
            home_score=13, away_score=16, status='final',
        )
        p = Pick.objects.create(
            user=picker, game=flexed_out, league=league,
            picked_team='New England Patriots',
        )
        p.calculate_result()
        assert p.is_correct is True

        row = next(r for r in league.get_standings() if r['user'] == picker)
        assert row['wins'] == 0
        assert row['total_points'] == 0
        assert row['missed'] == 1
        assert row['losses'] == 1


@pytest.mark.django_db
class TestLeagueGroupPicks:
    """The group pick sheet shows every member's picks to fellow members (picks
    are intentionally not hidden), with results filling in as games finish."""

    @pytest.fixture(autouse=True)
    def _all_primetime(self, monkeypatch):
        # Make the fixture game count as primetime regardless of exact kickoff.
        monkeypatch.setattr(Game, 'is_primetime', property(lambda self: True))

    def _board(self, league):
        game = Game.objects.create(
            game_id='grp_1', season=2026, week=3, game_type='regular',
            start_time=timezone.now() + timedelta(days=2),
            home_team='Philadelphia Eagles', away_team='Dallas Cowboys',
            status='scheduled',
        )
        from apps.picks.models import Pick
        # Commissioner is auto-added, but be explicit so the row always renders.
        LeagueMembership.objects.get_or_create(user=league.commissioner, league=league)
        Pick.objects.create(user=league.commissioner, game=game, league=league, picked_team='Dallas Cowboys')
        member = make_user('grpmember', 'GrpTeam')
        LeagueMembership.objects.get_or_create(user=member, league=league)
        Pick.objects.create(user=member, game=game, league=league, picked_team='Philadelphia Eagles')
        return game, member

    def test_member_sees_every_other_pick(self, league):
        game, member = self._board(league)
        client = Client()
        client.force_login(member)
        body = client.get(reverse('league_picks', args=[league.id]) + '?week=3').content.decode()
        # Both members' picks are visible to this member.
        assert 'Cowboys' in body   # commissioner's pick
        assert 'Eagles' in body    # own pick
        assert league.commissioner.username in body

    def test_results_color_after_final(self, league):
        game, member = self._board(league)
        # Eagles win → the member who took Eagles is correct, commissioner wrong.
        game.home_score, game.away_score, game.status = 24, 20, 'final'
        game.save()
        from apps.picks.models import Pick
        for p in Pick.objects.filter(game=game):
            p.calculate_result()
        client = Client()
        client.force_login(member)
        resp = client.get(reverse('league_picks', args=[league.id]) + '?week=3')
        row_by_user = {r['member'].id: r for r in resp.context['rows']}
        assert row_by_user[member.id]['cells'][0]['state'] == 'correct'
        assert row_by_user[league.commissioner.id]['cells'][0]['state'] == 'incorrect'

    def test_share_is_a_clean_link_not_a_roster_dump(self, league):
        game, member = self._board(league)
        client = Client()
        client.force_login(member)
        resp = client.get(reverse('league_picks', args=[league.id]) + '?week=3')
        payload = resp.context['share_payload']
        assert 'Group Picks' in payload['title']
        # Share is now just a link to the public standings page — no per-game
        # roster of who-picked-what.
        assert 'rows' not in payload
        assert payload['url'].endswith(
            reverse('public_standings', args=[league.join_code])
        )
        body = resp.content.decode()
        assert 'share-picks-btn' in body             # Share button rendered
        assert 'share-picks-data' in body            # embedded JSON payload

    def test_consensus_and_open_summary(self, league):
        game, member = self._board(league)  # 2 members, 1 upcoming game, split pick
        client = Client()
        client.force_login(member)
        resp = client.get(reverse('league_picks', args=[league.id]) + '?week=3')
        g = resp.context['games'][0]
        # Consensus reflects the room split (Cowboys 1, Eagles 1).
        assert g.total_picks == 2
        assert dict(g.pick_counts) == {'Cowboys': 1, 'Eagles': 1}
        # Game hasn't kicked off, so the open-week summary shows everyone locked in.
        assert resp.context['open_count'] == 1
        assert resp.context['picks_in'] == 2
        assert resp.context['picks_out'] == 0
        assert 'Consensus' in resp.content.decode()

    def test_non_member_is_redirected(self, league, outsider):
        self._board(league)
        client = Client()
        client.force_login(outsider)
        resp = client.get(reverse('league_picks', args=[league.id]))
        assert resp.status_code == 302

    def test_login_required(self, league):
        resp = Client().get(reverse('league_picks', args=[league.id]))
        assert resp.status_code == 302
