import io
import logging
import re

import chess
import chess.pgn
from django.core.cache import cache

from IIITChessClub.lichess import request_json

logger = logging.getLogger(__name__)

LICHESS_PUZZLE_API = "https://lichess.org/api/puzzle/"
ONE_HOUR = 60 * 60
ONE_DAY = 24 * ONE_HOUR


def get_daily_puzzle():
    puzzle = cache.get("lichess_daily_puzzle")
    if puzzle is None:
        puzzle = download_puzzle("daily")
        if puzzle:
            cache.set("lichess_daily_puzzle", puzzle, ONE_HOUR)
            cache.set(puzzle_cache_key(puzzle["id"]), puzzle, ONE_DAY)
    return puzzle


def get_puzzle(puzzle_id):
    if not re.fullmatch(r"[A-Za-z0-9]{1,10}", puzzle_id):
        return None

    puzzle = cache.get(puzzle_cache_key(puzzle_id))
    if puzzle is None:
        puzzle = download_puzzle(puzzle_id)
        if puzzle:
            cache.set(puzzle_cache_key(puzzle_id), puzzle, ONE_DAY)
    return puzzle


def puzzle_cache_key(puzzle_id):
    return f"lichess_puzzle:{puzzle_id}"


def download_puzzle(path):
    response = request_json(
        LICHESS_PUZZLE_API + path,
        method="GET",
        headers={"User-Agent": "ChessClubIIIT"},
        timeout=5,
    )
    if not response["ok"]:
        logger.warning("Could not load Lichess puzzle %r: %s", path, response.get("message"))
        return None
    try:
        return read_puzzle(response["data"])
    except (ValueError, KeyError, TypeError) as error:
        logger.warning("Could not load Lichess puzzle %r: %s", path, error)
        return None


def read_puzzle(data):
    puzzle = data["puzzle"]
    game = data["game"]
    return {
        "id": puzzle["id"],
        "fen": puzzle["fen"],
        "game_moves": moves_before_puzzle(game.get("pgn", ""), puzzle["fen"]),
        "players": read_players(game),
        "game_label": game_label(game),
        "last_move": puzzle["lastMove"],
        "solution": puzzle["solution"],
        "rating": puzzle["rating"],
        "themes": [readable_theme(theme) for theme in puzzle["themes"]],
        "lichess_url": f"https://lichess.org/training/{puzzle['id']}",
    }


def read_players(game):
    players = {
        "w": {"name": "White", "rating": None},
        "b": {"name": "Black", "rating": None},
    }
    for player in game.get("players", []):
        color = "w" if player.get("color") == "white" else "b"
        players[color] = {"name": player.get("name") or "Anonymous", "rating": player.get("rating")}
    return players


def game_label(game):
    speed = game.get("perf", {}).get("name", "")
    clock = game.get("clock", "")
    return " · ".join(part for part in (speed, clock) if part)


def moves_before_puzzle(pgn, puzzle_fen):
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        return []

    board = game.board()
    moves = []
    for move in game.mainline_moves():
        moves.append(move.uci())
        board.push(move)

    puzzle_board = chess.Board(puzzle_fen)
    reaches_puzzle = board.board_fen() == puzzle_board.board_fen() and board.turn == puzzle_board.turn
    return moves if reaches_puzzle else []


def readable_theme(theme):
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", theme).capitalize()
