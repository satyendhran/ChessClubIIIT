import json
from functools import wraps

from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .checker import check_moves, next_solution_move
from .leaderboard import BOARDS, PERIODS, standings
from .lichess import get_daily_puzzle, get_puzzle
from .scoring import (
    CLEAN_SOLVE_POINTS,
    SOLVED_AFTER_MISTAKE_POINTS,
    SOLVED_WITH_HINT_POINTS,
    find_attempt,
    ranked_attempt,
    record_hint,
    record_move_check,
    record_solution_shown,
    save_daily_puzzle,
    score_message,
)


def daily_puzzle(request):
    puzzle = get_daily_puzzle()
    if puzzle is None:
        return render(request, "puzzle.html", {"puzzle": None})

    save_daily_puzzle(puzzle)
    attempt = find_attempt(request.user, puzzle["id"])
    return render(request, "puzzle.html", {
        "puzzle": without_solution(puzzle),
        "score_message": score_message(request.user, attempt, puzzle["id"]),
    })


def puzzle_request(view):
    @require_POST
    @wraps(view)
    def read_request(request):
        try:
            body = json.loads(request.body)
            puzzle_id = body["puzzle_id"]
            moves = body["moves"]
        except (ValueError, KeyError, TypeError):
            return JsonResponse({"error": "Invalid request."}, status=400)

        if not isinstance(puzzle_id, str) or not isinstance(moves, list):
            return JsonResponse({"error": "Invalid request."}, status=400)
        if not all(isinstance(move, str) for move in moves):
            return JsonResponse({"error": "Invalid request."}, status=400)

        puzzle = get_puzzle(puzzle_id)
        if puzzle is None:
            return JsonResponse({"error": "This puzzle is not available right now."}, status=503)

        return view(request, puzzle, moves)

    return read_request


@puzzle_request
def check_puzzle(request, puzzle, moves):
    player_moved_last = len(moves) % 2 == 1
    if not player_moved_last:
        return JsonResponse({"error": "Send the moves up to your latest move."}, status=400)

    result = check_moves(puzzle, moves)
    attempt = ranked_attempt(request.user, puzzle["id"])
    if attempt:
        attempt = record_move_check(attempt, moves, result["result"])
    if result["result"] == "solved":
        result["score_message"] = score_message(request.user, attempt, puzzle["id"])
    return JsonResponse(result)


@puzzle_request
def puzzle_hint(request, puzzle, moves):
    hint = next_solution_move(puzzle, moves)
    if hint is None:
        return JsonResponse({"error": "There is no hint for this position."}, status=400)

    attempt = ranked_attempt(request.user, puzzle["id"])
    if attempt:
        record_hint(attempt)
    return JsonResponse({"hint": hint})


@puzzle_request
def puzzle_solution(request, puzzle, moves):
    attempt = ranked_attempt(request.user, puzzle["id"])
    if attempt:
        attempt = record_solution_shown(attempt)
    return JsonResponse({
        "solution": puzzle["solution"],
        "score_message": score_message(request.user, attempt, puzzle["id"]),
    })


def puzzle_leaderboard(request):
    board = request.GET.get("board") if request.GET.get("board") in BOARDS else "overall"
    period = request.GET.get("period") if request.GET.get("period") in PERIODS else "all"

    rows = standings(board, period)
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    members = get_user_model().objects.in_bulk([row["user_id"] for row in page])
    for row in page:
        row["member"] = members[row["user_id"]]

    my_row = None
    my_recent_attempts = []
    if request.user.is_authenticated:
        my_row = next((row for row in rows if row["user_id"] == request.user.id), None)
        my_recent_attempts = request.user.puzzle_attempts.select_related("puzzle").order_by("-started_at")[:10]

    return render(request, "puzzle_leaderboard.html", {
        "boards": BOARDS,
        "periods": PERIODS,
        "board": board,
        "period": period,
        "page": page,
        "my_row": my_row,
        "my_recent_attempts": my_recent_attempts,
        "points": {"clean": CLEAN_SOLVE_POINTS, "mistake": SOLVED_AFTER_MISTAKE_POINTS, "hint": SOLVED_WITH_HINT_POINTS},
    })


def without_solution(puzzle):
    if puzzle is None:
        return None
    return {key: value for key, value in puzzle.items() if key != "solution"}
