from datetime import datetime, time, timedelta
from django.utils import timezone
import pytz

# Define primetime start time (8:00 PM)
PRIMETIME_START = time(20, 0)


def get_current_nfl_week():
    """
    Calculate the current NFL week number based on actual NFL schedule.
    NFL season typically starts first Thursday after Labor Day.
    During off-season, defaults to Week 1 (not latest scheduled week).
    """
    try:
        now = timezone.now()
        current_date = now.date()
        year = current_date.year

        season_start = datetime(year, 9, 5).date()

        if current_date < season_start:
            # Before this year's season starts
            # Check if we're still in last year's season (Jan/Feb playoffs)
            prev_season_start = datetime(year - 1, 9, 5).date()
            days_since_prev = (current_date - prev_season_start).days
            prev_week = (days_since_prev // 7) + 1
            if prev_week <= 22:
                # Still in last year's playoffs/season window
                from apps.games.models import Game
                latest = Game.objects.filter(
                    status='scheduled',
                    start_time__lte=now + timedelta(days=14)
                ).order_by('-week').values_list('week', flat=True).first()
                if latest:
                    return latest
            # Off-season: default to Week 1
            return 1

        days_since_start = (current_date - season_start).days
        week_number = (days_since_start // 7) + 1

        if week_number > 18:
            # Post regular season — check for playoff games
            from apps.games.models import Game
            latest = Game.objects.filter(
                status='scheduled',
                start_time__lte=now + timedelta(days=14)
            ).order_by('-week').values_list('week', flat=True).first()
            if latest:
                return latest
            return 18

        return max(1, week_number)

    except Exception:
        return 1


def get_nfl_week_dates(week_number=None):
    """
    Get the start and end dates for a specific NFL week.
    NFL weeks typically run Thursday to Wednesday.
    For off-season/playoffs, queries the database for actual game dates.
    """
    if week_number is None:
        week_number = get_current_nfl_week()

    try:
        from apps.games.models import Game
        games_in_week = Game.objects.filter(week=week_number, game_type='regular').order_by('start_time')
        if games_in_week.exists():
            first_game = games_in_week.first()
            last_game = games_in_week.last()
            week_start = first_game.start_time.date() - timedelta(days=1)
            week_end = last_game.start_time.date() + timedelta(days=1)
            return week_start, week_end
    except Exception:
        pass

    try:
        now = timezone.now()
        year = now.year

        season_start = datetime(year, 9, 5).date()

        if now.date() < season_start:
            season_start = datetime(year - 1, 9, 5).date()

        week_start = season_start + timedelta(weeks=week_number - 1)

        days_to_thursday = (3 - week_start.weekday()) % 7
        week_start = week_start + timedelta(days=days_to_thursday)

        week_end = week_start + timedelta(days=6)

        return week_start, week_end

    except Exception:
        today = timezone.now().date()
        week_start = today - timedelta(days=today.weekday())
        week_end = week_start + timedelta(days=6)
        return week_start, week_end


def get_current_week_dates():
    """
    Get the current NFL week dates (Thursday to Wednesday).
    This replaces the old calendar week function.
    """
    return get_nfl_week_dates()


def season_has_started():
    """Return True once the current season's first game has kicked off.

    League membership closes at this point — the same way ESPN/Yahoo/CBS
    pick'em pools lock entry once games have been played, so nobody can join
    late and back-fill picks. Scoped to the latest season loaded in the DB so
    stale prior-season data doesn't keep new leagues locked during the
    off-season (before the new schedule's first game).
    """
    from apps.games.models import Game

    season = (
        Game.objects.order_by('-season')
        .values_list('season', flat=True)
        .first()
    )
    if season is None:
        return False

    first_kickoff = (
        Game.objects.filter(season=season)
        .order_by('start_time')
        .values_list('start_time', flat=True)
        .first()
    )
    if first_kickoff is None:
        return False

    if timezone.is_naive(first_kickoff):
        first_kickoff = pytz.UTC.localize(first_kickoff)

    return timezone.now() >= first_kickoff


def current_season_start():
    """Kickoff of the latest season's first game (tz-aware), or None.

    Used to backdate a late member's join date so the standings auto-loss rule
    holds them responsible for every primetime game already played this season.
    """
    from apps.games.models import Game

    season = (
        Game.objects.order_by('-season')
        .values_list('season', flat=True)
        .first()
    )
    if season is None:
        return None

    first_kickoff = (
        Game.objects.filter(season=season)
        .order_by('start_time')
        .values_list('start_time', flat=True)
        .first()
    )
    if first_kickoff is None:
        return None
    if timezone.is_naive(first_kickoff):
        first_kickoff = pytz.UTC.localize(first_kickoff)
    return first_kickoff


def filter_primetime_games(games_queryset):
    """
    Filter games queryset to only include primetime games.
    Enhanced to handle edge cases better.
    """
    try:
        eastern = pytz.timezone('US/Eastern')
        primetime_games = []
        
        for game in games_queryset:
            try:
                # Check if game has is_primetime property first
                if hasattr(game, 'is_primetime') and game.is_primetime:
                    primetime_games.append(game)
                else:
                    # Fallback: check time manually
                    if game.start_time:
                        et_time = game.start_time.astimezone(eastern)
                        if et_time.time() >= PRIMETIME_START:
                            primetime_games.append(game)
            except (AttributeError, TypeError):
                # Skip games that don't have proper start_time
                continue
        
        return primetime_games
    
    except Exception:
        # If filtering fails, return empty list
        return []


def is_primetime_game(game):
    """
    Check if a single game is a primetime game.
    Enhanced with better logic.
    """
    try:
        # Check if game has is_primetime property first
        if hasattr(game, 'is_primetime'):
            return game.is_primetime
        
        # Fallback: check time manually
        if not game.start_time:
            return False
            
        eastern = pytz.timezone('US/Eastern')
        et_time = game.start_time.astimezone(eastern)
        
        # Check for primetime slots:
        # Monday Night Football (8:20 PM ET)
        # Thursday Night Football (8:20 PM ET) 
        # Sunday Night Football (8:20 PM ET)
        # Holiday games (any time)
        
        weekday = et_time.weekday()  # 0=Monday, 3=Thursday, 6=Sunday
        game_time = et_time.time()
        
        # Monday, Thursday, Sunday night games
        if weekday in [0, 3, 6] and game_time >= PRIMETIME_START:
            return True
            
        # Holiday games (check specific dates)
        if is_holiday_game(et_time.date()):
            return True
            
        return False
    
    except (AttributeError, TypeError):
        return False


def is_holiday_game(game_date):
    """Check if a game is on a holiday."""
    year = game_date.year
    
    # Thanksgiving (4th Thursday of November)
    thanksgiving = get_thanksgiving_date(year)
    if game_date == thanksgiving:
        return True
        
    # Christmas games
    if game_date.month == 12 and game_date.day in [24, 25]:
        return True
        
    # New Year's Day games
    if game_date.month == 1 and game_date.day == 1:
        return True
        
    return False


def get_thanksgiving_date(year):
    """Return the date of Thanksgiving (4th Thursday of November)."""
    from datetime import date
    nov1 = date(year, 11, 1)
    first_thursday = nov1 + timedelta(days=(3 - nov1.weekday()) % 7)
    return first_thursday + timedelta(weeks=3)


def debug_primetime_games():
    """
    Debug function to check what games are being considered primetime.
    You can call this in Django shell to troubleshoot.
    """
    from apps.games.models import Game
    
    week_start, week_end = get_current_week_dates()
    games = Game.objects.filter(
        start_time__date__gte=week_start,
        start_time__date__lte=week_end,
    )
    
    print(f"NFL Week dates: {week_start} to {week_end}")
    print(f"Total games found: {games.count()}")
    
    for game in games:
        is_pt = is_primetime_game(game)
        et_time = game.display_time_et
        print(f"{game.away_team} @ {game.home_team}")
        print(f"  Start time: {et_time}")
        print(f"  Primetime: {is_pt}")
        print(f"  Model says primetime: {game.is_primetime}")
        print("---")
    
    primetime_games = [g for g in games if is_primetime_game(g)]
    print(f"Primetime games found: {len(primetime_games)}")
    
    return games, primetime_games