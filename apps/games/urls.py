#apps/games/urls.py
from django.urls import path
from . import views

urlpatterns = [
    path('schedule/', views.weekly_primetime_view, name='games_schedule'),
    path('scores/', views.weekly_score_view, name='view_score'),
    path('internal/espn-scoreboard/', views.espn_scoreboard_proxy, name='espn_scoreboard_proxy'),
]

