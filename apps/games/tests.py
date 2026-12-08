import pytest
from apps.games.models import Game
from django.utils import timezone
from datetime import timedelta, datetime
import pytz


@pytest.mark.django_db
class TestUpdateScoresEspnDate:
    """The score updater must query ESPN by the game's EASTERN date. A primetime
    kickoff (e.g. Wed 8:15 PM ET) is stored as the next day in UTC, so using the
    UTC date silently misses the game and picks never grade."""

    def _wed_opener(self):
        eastern = pytz.timezone('US/Eastern')
        kickoff = eastern.localize(datetime(2026, 9, 9, 20, 15))  # Wed 8:15 PM ET
        return Game.objects.create(
            game_id='opener_2026', season=2026, week=1, game_type='regular',
            start_time=kickoff, home_team='Kansas City Chiefs',
            away_team='Los Angeles Chargers', status='scheduled',
        )

    def test_candidate_dates_prefer_eastern_date(self):
        from apps.games.management.commands.update_scores import Command
        game = self._wed_opener()
        game.refresh_from_db()  # start_time now comes back as UTC (the real skew)
        dates = Command()._candidate_dates(game)
        # ET date (Sep 9) must be tried first; the UTC date (Sep 10) is a fallback.
        assert dates[0] == '20260909'
        assert '20260910' in dates
        assert game.start_time.strftime('%Y%m%d') == '20260910'  # the old buggy value


class _FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.content = b'{}'
        self.text = '' if status_code == 200 else 'Access Denied'
        self.headers = {'Content-Type': 'application/json'}

    def json(self):
        return self._payload


class TestEspnProxyFallback:
    """ESPN 403s the cron containers but not the web service, so the jobs
    retry through the web app's token-protected proxy."""

    def test_falls_back_to_web_proxy_on_403(self, monkeypatch, settings):
        from apps.games import espn
        settings.SITE_URL = 'https://example.test'
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append((url, params, headers))
            return _FakeResponse(403 if url in espn.SCOREBOARD_URLS else 200)

        monkeypatch.setattr(espn.requests, 'get', fake_get)
        response, via_proxy = espn.fetch_scoreboard({'dates': '20261203'})

        assert via_proxy is True and response.status_code == 200
        assert [c[0] for c in calls[:2]] == list(espn.SCOREBOARD_URLS)
        proxy_url, params, headers = calls[2]
        assert proxy_url == 'https://example.test/games/internal/espn-scoreboard/'
        assert params == {'dates': '20261203'}
        assert headers[espn.PROXY_TOKEN_HEADER] == espn.proxy_token()

    def test_tries_next_espn_host_before_proxy(self, monkeypatch):
        from apps.games import espn
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            return _FakeResponse(403 if url == espn.SCOREBOARD_URLS[0] else 200)

        monkeypatch.setattr(espn.requests, 'get', fake_get)
        response, via_proxy = espn.fetch_scoreboard({'dates': '20261203'})
        assert via_proxy is False and response.status_code == 200
        assert calls == list(espn.SCOREBOARD_URLS)

    def test_no_proxy_when_direct_succeeds(self, monkeypatch):
        from apps.games import espn
        monkeypatch.setattr(espn.requests, 'get', lambda *a, **k: _FakeResponse(200))
        _, via_proxy = espn.fetch_scoreboard({'dates': '20261203'})
        assert via_proxy is False

    def test_params_limited_to_numeric_scoreboard_filters(self):
        from apps.games.espn import clean_params
        assert clean_params({'dates': '20261203', 'week': 13, 'url': 'x', 'seasontype': '2;x'}) == {
            'dates': '20261203', 'week': '13',
        }


@pytest.mark.django_db
class TestEspnProxyView:
    def test_rejects_missing_or_bad_token(self, client):
        url = '/games/internal/espn-scoreboard/?dates=20261203'
        assert client.get(url).status_code == 403
        assert client.get(url, HTTP_X_ESPN_PROXY_TOKEN='nope').status_code == 403

    def test_forwards_scoreboard_with_valid_token(self, client, monkeypatch):
        from apps.games import espn
        seen = {}

        def fake_get(url, params=None, headers=None, timeout=None):
            seen.update(url=url, params=params)
            return _FakeResponse(200)

        monkeypatch.setattr(espn.requests, 'get', fake_get)
        resp = client.get(
            '/games/internal/espn-scoreboard/?dates=20261203&evil=1',
            HTTP_X_ESPN_PROXY_TOKEN=espn.proxy_token(),
        )
        assert resp.status_code == 200
        assert seen == {'url': espn.SCOREBOARD_URL, 'params': {'dates': '20261203'}}


@pytest.mark.django_db
class TestUpdateScoresFetchesEachDateOnce:
    def test_one_fetch_per_date(self, monkeypatch):
        from io import StringIO
        from django.core.management import call_command
        from apps.games.management.commands import update_scores
        start = timezone.now() - timedelta(hours=2)
        for i in range(3):
            Game.objects.create(
                game_id=f'same_day_{i}', season=2026, week=13, game_type='regular',
                start_time=start, home_team=f'Home {i}', away_team=f'Away {i}',
                status='scheduled',
            )
        fetched = []

        def fake_fetch(params, timeout=15):
            fetched.append(params['dates'])
            return _FakeResponse(200, {'events': []}), False

        monkeypatch.setattr(update_scores, 'fetch_scoreboard', fake_fetch)
        call_command('update_scores', stdout=StringIO())
        assert len(fetched) == len(set(fetched))


@pytest.mark.django_db
class TestGameWinner:
    def test_home_team_wins(self, finished_game):
        assert finished_game.winner == 'Kansas City Chiefs'

    def test_away_team_wins(self, db):
        game = Game.objects.create(
            game_id='away_wins', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(days=1),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            home_score=20, away_score=31, status='final',
        )
        assert game.winner == 'Buffalo Bills'

    def test_tie_game(self, db):
        game = Game.objects.create(
            game_id='tie_game', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(days=1),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            home_score=24, away_score=24, status='final',
        )
        assert game.winner == 'tie'

    def test_no_winner_when_not_final(self, future_game):
        assert future_game.winner is None

    def test_no_winner_when_scores_missing(self, db):
        game = Game.objects.create(
            game_id='no_scores', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(days=1),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            status='final',
        )
        assert game.winner is None


@pytest.mark.django_db
class TestGamePickability:
    def test_can_pick_future_game(self, future_game):
        assert future_game.can_make_picks() is True

    def test_cannot_pick_started_game(self, finished_game):
        assert finished_game.can_make_picks() is False

    def test_cannot_pick_in_progress_game(self, db):
        game = Game.objects.create(
            game_id='in_progress_1', season=2026, week=1, game_type='regular',
            start_time=timezone.now() - timedelta(hours=1),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            status='in_progress',
        )
        assert game.can_make_picks() is False

    def test_is_locked_matches_can_make_picks(self, future_game, finished_game):
        assert future_game.is_locked is False
        assert finished_game.is_locked is True


@pytest.mark.django_db
class TestGamePrimetime:
    def test_thursday_night_is_primetime(self, thursday_night_game):
        assert thursday_night_game.is_primetime is True

    def test_sunday_afternoon_not_primetime(self, sunday_afternoon_game):
        assert sunday_afternoon_game.is_primetime is False

    def test_playoff_game_is_primetime(self, db):
        game = Game.objects.create(
            game_id='playoff_1', season=2026, week=19, game_type='playoff',
            start_time=timezone.now() + timedelta(days=30),
            home_team='Kansas City Chiefs', away_team='Buffalo Bills',
            status='scheduled',
        )
        assert game.is_primetime is True

    def test_superbowl_is_primetime(self, db):
        game = Game.objects.create(
            game_id='sb_1', season=2026, week=21, game_type='superbowl',
            start_time=timezone.now() + timedelta(days=60),
            home_team='Kansas City Chiefs', away_team='Philadelphia Eagles',
            status='scheduled',
        )
        assert game.is_primetime is True

    def test_monday_night_is_primetime(self, db):
        eastern = pytz.timezone('US/Eastern')
        next_monday = timezone.now() + timedelta(days=(0 - timezone.now().weekday()) % 7 + 7)
        game_time = eastern.localize(
            datetime(next_monday.year, next_monday.month, next_monday.day, 20, 15)
        )
        game = Game.objects.create(
            game_id='mnf_1', season=2026, week=3, game_type='regular',
            start_time=game_time,
            home_team='San Francisco 49ers', away_team='Dallas Cowboys',
            status='scheduled',
        )
        assert game.is_primetime is True
        assert game.primetime_type == 'Monday Night'

    def test_sunday_night_is_primetime(self, db):
        eastern = pytz.timezone('US/Eastern')
        next_sunday = timezone.now() + timedelta(days=(6 - timezone.now().weekday()) % 7 + 7)
        game_time = eastern.localize(
            datetime(next_sunday.year, next_sunday.month, next_sunday.day, 20, 20)
        )
        game = Game.objects.create(
            game_id='snf_1', season=2026, week=3, game_type='regular',
            start_time=game_time,
            home_team='Green Bay Packers', away_team='Chicago Bears',
            status='scheduled',
        )
        assert game.is_primetime is True
        assert game.primetime_type == 'Sunday Night'


@pytest.mark.django_db
class TestGameLogos:
    def test_home_logo_found(self, finished_game):
        assert finished_game.home_logo == 'https://a.espncdn.com/i/teamlogos/nfl/500/kc.png'

    def test_away_logo_found(self, finished_game):
        assert finished_game.away_logo == 'https://a.espncdn.com/i/teamlogos/nfl/500/buf.png'

    def test_logo_none_for_unknown_team(self, db):
        game = Game.objects.create(
            game_id='unknown_team', season=2026, week=1, game_type='regular',
            start_time=timezone.now() + timedelta(days=1),
            home_team='London Silly Nannies', away_team='Mars Aliens',
            status='scheduled',
        )
        assert game.home_logo is None
        assert game.away_logo is None


@pytest.mark.django_db
class TestGameStatus:
    def test_is_finished_final(self, finished_game):
        assert finished_game.is_finished is True

    def test_is_finished_scheduled(self, future_game):
        assert future_game.is_finished is False

    def test_display_status(self, finished_game, future_game):
        assert finished_game.display_status == 'Final'
        assert future_game.display_status == 'Scheduled'

    def test_str_representation(self, finished_game):
        assert str(finished_game) == 'Buffalo Bills @ Kansas City Chiefs (Week 1)'
