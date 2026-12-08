from django.core.management.base import BaseCommand
from django.utils import timezone
from datetime import timedelta
from apps.games.models import Game
from apps.games.espn import fetch_scoreboard
from apps.picks.models import Pick


class Command(BaseCommand):
    help = 'Update scores for recent and live games'

    def add_arguments(self, parser):
        parser.add_argument(
            '--days',
            type=int,
            default=7,
            help='Number of days to look back for games (default: 7)',
        )
        parser.add_argument(
            '--live-only',
            action='store_true',
            help='Only update games currently in progress',
        )

    def handle(self, *args, **options):
        days_back = options['days']
        live_only = options['live_only']
        self._events_cache = {}
        
        # Calculate date range
        end_date = timezone.now()
        start_date = end_date - timedelta(days=days_back)
        
        # Get games to update
        games_query = Game.objects.filter(
            start_time__gte=start_date,
            start_time__lte=end_date
        )
        
        if live_only:
            games_query = games_query.filter(status='in_progress')
        else:
            # Update scheduled games that should have started, in-progress, and recent finals
            games_query = games_query.exclude(status='cancelled')
        
        games_to_update = games_query.order_by('start_time')
        total_games = games_to_update.count()
        
        self.stdout.write(f"Found {total_games} games to check for score updates")
        
        updated_count = 0
        for game in games_to_update:
            try:
                if self._update_game_score(game):
                    updated_count += 1
                    self.stdout.write(
                        self.style.SUCCESS(
                            f"✓ Updated: {game.away_team} @ {game.home_team} - "
                            f"{game.away_score or 0}-{game.home_score or 0} ({game.status})"
                        )
                    )
                    
                    # Update pick results if game is final
                    if game.status == 'final':
                        picks_updated = game.update_pick_results()
                        if picks_updated > 0:
                            self.stdout.write(
                                f"  Updated {picks_updated} pick results"
                            )
            except Exception as e:
                self.stdout.write(
                    self.style.ERROR(
                        f"✗ Error updating {game.away_team} @ {game.home_team}: {e}"
                    )
                )
        
        self.stdout.write(
            self.style.SUCCESS(
                f"\nScore update complete! Updated {updated_count} of {total_games} games"
            )
        )
    
    def _candidate_dates(self, game):
        """ESPN scoreboard dates to try for this game, most-likely first.

        ESPN lists a game under its EASTERN calendar date, but start_time is
        stored in UTC. For 8:15/8:20 PM ET primetime kickoffs the UTC date rolls
        to the next day, so querying the UTC date silently misses the game (it
        never goes final and picks never grade). Query the ET date first, then
        fall back to the UTC date to stay robust across any edge cases.
        """
        dates, seen = [], set()
        for dt in (game.display_time_et, game.start_time):
            if not dt:
                continue
            key = dt.strftime('%Y%m%d')
            if key not in seen:
                seen.add(key)
                dates.append(key)
        return dates

    def _update_game_score(self, game):
        """Fetch and update score for a single game."""
        for game_date in self._candidate_dates(game):
            for event in self._events_for(game_date):
                if self._match_game(game, event):
                    return self._update_from_event(game, event)

        self.stdout.write(
            f"No ESPN match for {game.away_team} @ {game.home_team} "
            f"(tried {', '.join(self._candidate_dates(game))})"
        )
        return False
    
    def _events_for(self, game_date):
        """ESPN events for one scoreboard date, fetched once per run."""
        cache = self._events_cache
        if game_date in cache:
            return cache[game_date]

        events = []
        try:
            response, via_proxy = fetch_scoreboard({"dates": game_date})
            if response.status_code != 200:
                self.stdout.write(self.style.WARNING(
                    f"ESPN {game_date}{' (via web proxy)' if via_proxy else ''}: "
                    f"HTTP {response.status_code} {response.text[:200]!r}"
                ))
            else:
                events = response.json().get('events', [])
                if via_proxy:
                    self.stdout.write(f"ESPN {game_date}: fetched via web proxy")
                if not events:
                    self.stdout.write(self.style.WARNING(
                        f"ESPN {game_date}: 200 but no events"
                    ))
        except Exception as e:
            self.stdout.write(f"API error: {e}")
        cache[game_date] = events
        return events

    def _match_game(self, game, event):
        """Check if ESPN event matches our game"""
        competitors = event.get('competitions', [{}])[0].get('competitors', [])
        if len(competitors) < 2:
            return False
        
        # Get team names from ESPN
        home_team = next((c for c in competitors if c.get('homeAway') == 'home'), {})
        away_team = next((c for c in competitors if c.get('homeAway') == 'away'), {})
        
        home_name = home_team.get('team', {}).get('displayName', '')
        away_name = away_team.get('team', {}).get('displayName', '')
        
        # Match team names (handle slight variations)
        return (home_name in game.home_team or game.home_team in home_name) and \
               (away_name in game.away_team or game.away_team in away_name)
    
    def _update_from_event(self, game, event):
        """Update game with ESPN event data"""
        competition = event.get('competitions', [{}])[0]
        competitors = competition.get('competitors', [])
        
        if len(competitors) < 2:
            return False
        
        # Get scores
        home_team = next((c for c in competitors if c.get('homeAway') == 'home'), {})
        away_team = next((c for c in competitors if c.get('homeAway') == 'away'), {})
        
        old_home_score = game.home_score
        old_away_score = game.away_score
        old_status = game.status
        
        # Update scores
        try:
            game.home_score = int(home_team.get('score', 0))
            game.away_score = int(away_team.get('score', 0))
        except (ValueError, TypeError):
            pass
        
        # Update status
        status_detail = competition.get('status', {}).get('type', {})
        status_name = status_detail.get('name', '').lower()
        
        # ESPN status type names look like STATUS_FINAL / STATUS_IN_PROGRESS /
        # STATUS_HALFTIME / STATUS_SCHEDULED — match on substrings, not exact
        # strings (the old exact-match list never matched, so games never flipped
        # to in_progress).
        if 'final' in status_name:
            game.status = 'final'
        elif 'progress' in status_name or 'halftime' in status_name:
            game.status = 'in_progress'
        elif 'scheduled' in status_name or 'pre' in status_name:
            game.status = 'scheduled'
        
        # Check if anything changed
        if (game.home_score != old_home_score or 
            game.away_score != old_away_score or 
            game.status != old_status):
            game.save()
            return True
        
        return False