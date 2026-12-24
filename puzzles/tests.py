import json
from unittest.mock import patch
from urllib.error import URLError

from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .checker import check_moves, next_solution_move
from .lichess import download_puzzle, moves_before_puzzle, read_puzzle, readable_theme

GAME_PGN = (
    "d4 Nf6 e3 d6 Bd3 g6 f4 Bg7 Nf3 O-O O-O Nc6 Nbd2 e5 c3 Qe7 Qc2 Re8 Bc4 Bf5 Qd1 exf4 exf4 Qe3+ Rf2 Ng4 Ne4 Qxe4 Re2 Qxe2 Bxe2 Ne3 Bxe3 Rxe3 Qd2 Rae8 Re1"
    " Bg4 Bd1 Rxe1+ Nxe1 Bxd1 Qxd1 Ne7 Nf3 Nf5 Qa4 Re2 Qxa7 h6 Qb8+ Kh7 Qxb7 Ne3 Nh4 Nd1 h3 Bf6 Nf3 Ne3 Nh2 Bh4 Ng4 Re1+ Kh2 Nf1+ Kg1 Ng3+ Kf2"
)

LICHESS_RESPONSE = {
    "game": {
        "id": "goGjWEgd",
        "pgn": GAME_PGN,
        "perf": {"key": "blitz", "name": "Blitz"},
        "clock": "3+0",
        "players": [
            {"name": "Dukie-iv", "color": "white", "rating": 2164},
            {"name": "HolidayChess", "color": "black", "rating": 2165},
        ],
    },
    "puzzle": {
        "id": "aRsBu",
        "rating": 1723,
        "solution": ["g3e4", "f2f3", "e4d2"],
        "themes": ["discoveredCheck", "mateIn2"],
        "fen": "8/1Qp2p1k/3p2pp/8/3P1PNb/2P3nP/PP3KP1/4r3 b - - 1 1",
        "lastMove": "g1f2",
        "initialPly": 68,
    },
}

PUZZLE = read_puzzle(LICHESS_RESPONSE)

TWO_WAYS_TO_MATE = {
    "id": "mate1",
    "fen": "k7/8/1K6/8/8/8/8/6RR w - - 0 1",
    "solution": ["g1g8"],
}


class CheckMovesTests(TestCase):
    def test_right_first_move_gets_the_opponent_reply(self):
        self.assertEqual(check_moves(PUZZLE, ["g3e4"]), {"result": "correct", "reply": "f2f3"})

    def test_wrong_move(self):
        self.assertEqual(check_moves(PUZZLE, ["h4g5"]), {"result": "wrong"})

    def test_illegal_move(self):
        self.assertEqual(check_moves(PUZZLE, ["a1a8"]), {"result": "wrong"})

    def test_nonsense_move(self):
        self.assertEqual(check_moves(PUZZLE, ["hello"]), {"result": "wrong"})

    def test_whole_solution_is_solved(self):
        self.assertEqual(check_moves(PUZZLE, ["g3e4", "f2f3", "e4d2"]), {"result": "solved"})

    def test_wrong_last_move(self):
        self.assertEqual(check_moves(PUZZLE, ["g3e4", "f2f3", "e4g5"]), {"result": "wrong"})

    def test_any_checkmate_counts(self):
        self.assertEqual(check_moves(TWO_WAYS_TO_MATE, ["h1h8"]), {"result": "solved"})

    def test_too_many_moves(self):
        self.assertEqual(check_moves(TWO_WAYS_TO_MATE, ["g1g8", "a8a7", "h1h7"]), {"result": "wrong"})


class NextSolutionMoveTests(TestCase):
    def test_hint_at_the_start(self):
        self.assertEqual(next_solution_move(PUZZLE, []), "g3e4")

    def test_hint_after_the_opponent_replied(self):
        self.assertEqual(next_solution_move(PUZZLE, ["g3e4", "f2f3"]), "e4d2")

    def test_no_hint_on_the_opponents_turn(self):
        self.assertIsNone(next_solution_move(PUZZLE, ["g3e4"]))

    def test_no_hint_off_the_solution_line(self):
        self.assertIsNone(next_solution_move(PUZZLE, ["h4g5", "f2f3"]))

    def test_no_hint_when_solved(self):
        self.assertIsNone(next_solution_move(PUZZLE, ["g3e4", "f2f3", "e4d2"]))


class LichessTests(TestCase):
    def test_game_moves_lead_to_the_puzzle(self):
        self.assertEqual(len(PUZZLE["game_moves"]), 69)
        self.assertEqual(PUZZLE["game_moves"][0], "d2d4")
        self.assertEqual(PUZZLE["game_moves"][-1], "g1f2")

    def test_game_moves_dropped_when_they_do_not_reach_the_puzzle(self):
        self.assertEqual(moves_before_puzzle("1. e4 e5", PUZZLE["fen"]), [])

    def test_no_game_moves_without_pgn(self):
        self.assertEqual(moves_before_puzzle("", PUZZLE["fen"]), [])

    def test_read_puzzle(self):
        self.assertEqual(PUZZLE["id"], "aRsBu")
        self.assertEqual(PUZZLE["last_move"], "g1f2")
        self.assertEqual(PUZZLE["themes"], ["Discovered check", "Mate in 2"])
        self.assertEqual(PUZZLE["lichess_url"], "https://lichess.org/training/aRsBu")

    def test_players_and_game_label(self):
        self.assertEqual(PUZZLE["players"]["w"], {"name": "Dukie-iv", "rating": 2164})
        self.assertEqual(PUZZLE["players"]["b"], {"name": "HolidayChess", "rating": 2165})
        self.assertEqual(PUZZLE["game_label"], "Blitz · 3+0")

    def test_missing_players_get_plain_names(self):
        puzzle = read_puzzle({"game": {}, "puzzle": LICHESS_RESPONSE["puzzle"]})
        self.assertEqual(puzzle["players"]["w"], {"name": "White", "rating": None})
        self.assertEqual(puzzle["game_label"], "")

    def test_readable_theme(self):
        self.assertEqual(readable_theme("short"), "Short")
        self.assertEqual(readable_theme("backRankMate"), "Back rank mate")

    def test_lichess_down_gives_no_puzzle(self):
        with patch("IIITChessClub.lichess.urlopen", side_effect=URLError("down")):
            self.assertIsNone(download_puzzle("daily"))


@patch("puzzles.views.get_puzzle", return_value=PUZZLE)
@patch("puzzles.views.get_daily_puzzle", return_value=PUZZLE)
class PuzzleViewTests(TestCase):
    def setUp(self):
        cache.clear()

    def check(self, body):
        return self.client.post(reverse("check_puzzle"), json.dumps(body), content_type="application/json")

    def test_page_shows_puzzle_without_solution(self, *mocks):
        response = self.client.get(reverse("daily_puzzle"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, PUZZLE["fen"])
        self.assertNotContains(response, '"solution"')
        self.assertNotContains(response, "g3e4")
        self.assertNotContains(response, "e4d2")

    def test_page_when_lichess_is_down(self, daily_mock, *mocks):
        daily_mock.return_value = None
        response = self.client.get(reverse("daily_puzzle"))
        self.assertContains(response, "could not load today's puzzle")

    def test_check_right_move(self, *mocks):
        response = self.check({"puzzle_id": "aRsBu", "moves": ["g3e4"]})
        self.assertEqual(response.json(), {"result": "correct", "reply": "f2f3"})

    def test_check_wrong_move(self, *mocks):
        response = self.check({"puzzle_id": "aRsBu", "moves": ["h4g5"]})
        self.assertEqual(response.json(), {"result": "wrong"})

    def test_cannot_ask_for_next_move_without_playing(self, *mocks):
        self.assertEqual(self.check({"puzzle_id": "aRsBu", "moves": []}).status_code, 400)
        self.assertEqual(self.check({"puzzle_id": "aRsBu", "moves": ["g3e4", "f2f3"]}).status_code, 400)

    def test_bad_requests(self, *mocks):
        self.assertEqual(self.check({"moves": ["g3e4"]}).status_code, 400)
        self.assertEqual(self.check({"puzzle_id": "aRsBu", "moves": "g3e4"}).status_code, 400)
        self.assertEqual(self.check({"puzzle_id": "aRsBu", "moves": [1]}).status_code, 400)
        bad_json = self.client.post(reverse("check_puzzle"), "{", content_type="application/json")
        self.assertEqual(bad_json.status_code, 400)

    def test_unknown_puzzle(self, daily_mock, puzzle_mock):
        puzzle_mock.return_value = None
        self.assertEqual(self.check({"puzzle_id": "nope", "moves": ["g3e4"]}).status_code, 503)

    def test_hint(self, *mocks):
        response = self.client.post(reverse("puzzle_hint"), json.dumps({"puzzle_id": "aRsBu", "moves": []}),
                                    content_type="application/json")
        self.assertEqual(response.json(), {"hint": "g3e4"})

    def test_no_hint_on_the_opponents_turn(self, *mocks):
        response = self.client.post(reverse("puzzle_hint"), json.dumps({"puzzle_id": "aRsBu", "moves": ["g3e4"]}),
                                    content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_solution(self, *mocks):
        response = self.client.post(reverse("puzzle_solution"), json.dumps({"puzzle_id": "aRsBu", "moves": []}),
                                    content_type="application/json")
        self.assertEqual(response.json(), {"solution": ["g3e4", "f2f3", "e4d2"]})

    def test_get_is_not_allowed(self, *mocks):
        self.assertEqual(self.client.get(reverse("check_puzzle")).status_code, 405)
