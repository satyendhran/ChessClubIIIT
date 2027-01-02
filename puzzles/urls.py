from django.urls import path

from . import views

urlpatterns = [
    path("", views.daily_puzzle, name="daily_puzzle"),
    path("check/", views.check_puzzle, name="check_puzzle"),
    path("hint/", views.puzzle_hint, name="puzzle_hint"),
    path("solution/", views.puzzle_solution, name="puzzle_solution"),
    path("leaderboard/", views.puzzle_leaderboard, name="puzzle_leaderboard"),
]
