from django.db import transaction
from django.utils import timezone

from .lichess import get_daily_puzzle
from .models import Puzzle, PuzzleAttempt

CLEAN_SOLVE_POINTS = 3
SOLVED_AFTER_MISTAKE_POINTS = 2
SOLVED_WITH_HINT_POINTS = 1


def points_for(attempt):
    if not attempt.solved or attempt.revealed_solution:
        return 0
    if attempt.used_hint:
        return SOLVED_WITH_HINT_POINTS
    if attempt.made_mistake:
        return SOLVED_AFTER_MISTAKE_POINTS
    return CLEAN_SOLVE_POINTS


def save_daily_puzzle(puzzle):
    club_puzzle, _ = Puzzle.objects.get_or_create(
        source=Puzzle.DAILY,
        external_id=puzzle["id"],
        defaults={
            "fen": puzzle["fen"],
            "solution": puzzle["solution"],
            "rating": puzzle["rating"],
            "themes": puzzle["themes"],
            "daily_date": timezone.localdate(),
        },
    )
    return club_puzzle


def find_attempt(user, puzzle_id):
    if not user.is_authenticated:
        return None
    return PuzzleAttempt.objects.filter(
        user=user, puzzle__source=Puzzle.DAILY, puzzle__external_id=puzzle_id
    ).first()


def ranked_attempt(user, puzzle_id):
    attempt = find_attempt(user, puzzle_id)
    if attempt is not None or not user.is_authenticated or not is_todays_daily(puzzle_id):
        return attempt

    club_puzzle = Puzzle.objects.filter(source=Puzzle.DAILY, external_id=puzzle_id).first()
    if club_puzzle is None:
        return None
    attempt, _ = PuzzleAttempt.objects.get_or_create(
        user=user, puzzle=club_puzzle, defaults={"puzzle_version": club_puzzle.version}
    )
    return attempt


def is_todays_daily(puzzle_id):
    daily = get_daily_puzzle()
    return daily is not None and daily["id"] == puzzle_id


def record_move_check(attempt, moves, result):
    with transaction.atomic():
        attempt = lock(attempt)
        if attempt.is_finished:
            return attempt

        if result == "wrong":
            attempt.made_mistake = True
        else:
            attempt.progress = max(attempt.progress, len(moves))

        if result == "solved":
            attempt.solved = True
            attempt.finished_at = timezone.now()
            attempt.points = points_for(attempt)
        attempt.save()
    return attempt


def record_hint(attempt):
    with transaction.atomic():
        attempt = lock(attempt)
        if not attempt.is_finished:
            attempt.used_hint = True
            attempt.save()
    return attempt


def record_solution_shown(attempt):
    with transaction.atomic():
        attempt = lock(attempt)
        if not attempt.is_finished:
            attempt.revealed_solution = True
            attempt.finished_at = timezone.now()
            attempt.points = 0
            attempt.save()
    return attempt


def score_message(user, attempt, puzzle_id):
    if not user.is_authenticated:
        return "Practice mode. Log in to earn leaderboard points."
    if attempt is None and not is_todays_daily(puzzle_id):
        return "This puzzle is practice only."
    if attempt is None or not attempt.is_finished:
        return "This puzzle counts toward the puzzle leaderboard."
    if attempt.solved:
        points = "point" if attempt.points == 1 else "points"
        return f"You earned {attempt.points} {points} for this puzzle. Replays are practice."
    return "You viewed the solution, so this puzzle scores 0. Replays are practice."


def lock(attempt):
    return PuzzleAttempt.objects.select_for_update().get(pk=attempt.pk)
