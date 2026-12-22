import json
from functools import wraps

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_POST

from .checker import check_moves, next_solution_move
from .lichess import get_daily_puzzle, get_puzzle


def daily_puzzle(request):
    puzzle = get_daily_puzzle()
    return render(request, "puzzle.html", {"puzzle": without_solution(puzzle)})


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
    return JsonResponse(check_moves(puzzle, moves))


@puzzle_request
def puzzle_hint(request, puzzle, moves):
    hint = next_solution_move(puzzle, moves)
    if hint is None:
        return JsonResponse({"error": "There is no hint for this position."}, status=400)
    return JsonResponse({"hint": hint})


@puzzle_request
def puzzle_solution(request, puzzle, moves):
    return JsonResponse({"solution": puzzle["solution"]})


def without_solution(puzzle):
    if puzzle is None:
        return None
    return {key: value for key, value in puzzle.items() if key != "solution"}
