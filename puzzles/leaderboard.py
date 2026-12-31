from django.db.models import Count, Q, Sum
from django.utils import timezone

from .models import Puzzle, PuzzleAttempt
from .scoring import CLEAN_SOLVE_POINTS

BOARDS = {"overall": "Overall", "daily": "Daily", "custom": "Custom"}
PERIODS = {"all": "All time", "month": "This month"}
SOURCE_FOR_BOARD = {"daily": Puzzle.DAILY, "custom": Puzzle.CUSTOM}


def standings(board, period):
    attempts = PuzzleAttempt.objects.all()
    if board in SOURCE_FOR_BOARD:
        attempts = attempts.filter(puzzle__source=SOURCE_FOR_BOARD[board])
    if period == "month":
        attempts = attempts.filter(started_at__gte=start_of_this_month())

    rows = (
        attempts.values("user_id")
        .annotate(
            total_points=Sum("points"),
            solved_count=Count("id", filter=Q(solved=True)),
            clean_count=Count("id", filter=Q(points=CLEAN_SOLVE_POINTS)),
            played_count=Count("id"),
        )
        .order_by("-total_points", "-solved_count", "user__username", "user_id")
    )
    return with_ranks(list(rows))


def with_ranks(rows):
    rank = 0
    previous_score = None
    for position, row in enumerate(rows, start=1):
        score = (row["total_points"], row["solved_count"])
        if score != previous_score:
            rank = position
            previous_score = score
        row["rank"] = rank
    return rows


def start_of_this_month():
    now = timezone.localtime()
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
