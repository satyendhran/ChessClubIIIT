import json
from unittest.mock import patch
from urllib.error import URLError

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .checker import check_moves, next_solution_move
from .leaderboard import standings
from .lichess import download_puzzle, moves_before_puzzle, read_puzzle, readable_theme
from .models import Puzzle, PuzzleAttempt
from .scoring import save_daily_puzzle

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
        with patch("puzzles.lichess.urlopen", side_effect=URLError("down")):
            self.assertIsNone(download_puzzle("daily"))


@patch("puzzles.scoring.get_daily_puzzle", return_value=PUZZLE)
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

    def test_unknown_puzzle(self, daily_mock, puzzle_mock, *mocks):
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
        self.assertEqual(response.json()["solution"], ["g3e4", "f2f3", "e4d2"])

    def test_get_is_not_allowed(self, *mocks):
        self.assertEqual(self.client.get(reverse("check_puzzle")).status_code, 405)


SOLUTION_LINE = ["g3e4", "f2f3", "e4d2"]


def post_json(client, name, moves):
    return client.post(reverse(name), json.dumps({"puzzle_id": "aRsBu", "moves": moves}), content_type="application/json")


@patch("puzzles.scoring.get_daily_puzzle", return_value=PUZZLE)
@patch("puzzles.views.get_puzzle", return_value=PUZZLE)
@patch("puzzles.views.get_daily_puzzle", return_value=PUZZLE)
class ScoringTests(TestCase):
    def setUp(self):
        self.member = get_user_model().objects.create_user("ada")
        self.client.force_login(self.member)
        save_daily_puzzle(PUZZLE)

    def attempt(self):
        return PuzzleAttempt.objects.get(user=self.member)

    def solve(self):
        post_json(self.client, "check_puzzle", SOLUTION_LINE[:1])
        return post_json(self.client, "check_puzzle", SOLUTION_LINE)

    def test_clean_solve_scores_three(self, *mocks):
        response = self.solve()
        attempt = self.attempt()
        self.assertTrue(attempt.solved)
        self.assertEqual(attempt.points, 3)
        self.assertEqual(attempt.progress, 3)
        self.assertIsNotNone(attempt.finished_at)
        self.assertIn("You earned 3 points", response.json()["score_message"])

    def test_solve_after_a_wrong_move_scores_two(self, *mocks):
        post_json(self.client, "check_puzzle", ["h4g5"])
        self.solve()
        self.assertEqual(self.attempt().points, 2)

    def test_solve_after_a_hint_scores_one(self, *mocks):
        post_json(self.client, "puzzle_hint", [])
        self.solve()
        self.assertEqual(self.attempt().points, 1)

    def test_showing_the_solution_scores_zero_and_ends_the_attempt(self, *mocks):
        post_json(self.client, "puzzle_solution", [])
        self.solve()
        attempt = self.attempt()
        self.assertTrue(attempt.revealed_solution)
        self.assertFalse(attempt.solved)
        self.assertEqual(attempt.points, 0)

    def test_replayed_solves_score_only_once(self, *mocks):
        self.solve()
        self.solve()
        post_json(self.client, "check_puzzle", SOLUTION_LINE)
        self.assertEqual(PuzzleAttempt.objects.count(), 1)
        self.assertEqual(standings("overall", "all")[0]["total_points"], 3)

    def test_hint_after_solving_changes_nothing(self, *mocks):
        self.solve()
        post_json(self.client, "puzzle_solution", [])
        attempt = self.attempt()
        self.assertFalse(attempt.revealed_solution)
        self.assertEqual(attempt.points, 3)

    def test_first_correct_move_records_progress(self, *mocks):
        post_json(self.client, "check_puzzle", SOLUTION_LINE[:1])
        attempt = self.attempt()
        self.assertEqual(attempt.progress, 1)
        self.assertFalse(attempt.is_finished)

    def test_logged_out_players_only_practice(self, *mocks):
        self.client.logout()
        response = self.solve()
        self.assertEqual(PuzzleAttempt.objects.count(), 0)
        self.assertIn("Practice mode", response.json()["score_message"])

    def test_old_puzzles_do_not_start_ranked_attempts(self, views_daily_mock, views_puzzle_mock, scoring_daily_mock):
        scoring_daily_mock.return_value = {**PUZZLE, "id": "other"}
        response = self.solve()
        self.assertEqual(PuzzleAttempt.objects.count(), 0)
        self.assertEqual(response.json()["score_message"], "This puzzle is practice only.")

    def test_puzzles_never_served_by_the_club_do_not_score(self, *mocks):
        Puzzle.objects.all().delete()
        self.solve()
        self.assertEqual(PuzzleAttempt.objects.count(), 0)

    def test_page_tells_the_member_their_score(self, *mocks):
        self.solve()
        response = self.client.get(reverse("daily_puzzle"))
        self.assertContains(response, "You earned 3 points for this puzzle")

    def test_page_invites_logged_out_players_to_log_in(self, *mocks):
        self.client.logout()
        response = self.client.get(reverse("daily_puzzle"))
        self.assertContains(response, "Log in to earn leaderboard points")


class LeaderboardTests(TestCase):
    def setUp(self):
        self.daily = Puzzle.objects.create(source=Puzzle.DAILY, external_id="d1", fen="8/8/8/8/8/8/8/8 w - - 0 1", solution=[])
        self.custom = Puzzle.objects.create(source=Puzzle.CUSTOM, external_id="c1", fen="8/8/8/8/8/8/8/8 w - - 0 1", solution=[])

    def member(self, username):
        return get_user_model().objects.create_user(username)

    def score(self, member, points, puzzle=None):
        puzzle = puzzle or Puzzle.objects.create(
            source=Puzzle.DAILY, external_id=f"p{Puzzle.objects.count()}", fen="8/8/8/8/8/8/8/8 w - - 0 1", solution=[]
        )
        return PuzzleAttempt.objects.create(
            user=member, puzzle=puzzle, puzzle_version=1, points=points, solved=points > 0
        )

    def test_ties_share_a_rank(self):
        self.score(self.member("bea"), 3)
        self.score(self.member("ada"), 3)
        self.score(self.member("cal"), 2)
        rows = standings("overall", "all")
        self.assertEqual([(row["rank"], row["total_points"]) for row in rows], [(1, 3), (1, 3), (3, 2)])
        self.assertEqual(rows[0]["user_id"], get_user_model().objects.get(username="ada").id)

    def test_more_solves_break_a_points_tie(self):
        ada = self.member("ada")
        self.score(ada, 3)
        dev = self.member("dev")
        for _ in range(3):
            self.score(dev, 1)
        rows = standings("overall", "all")
        self.assertEqual(rows[0]["user_id"], dev.id)
        self.assertEqual(rows[1]["rank"], 2)

    def test_boards_split_daily_and_custom(self):
        ada = self.member("ada")
        self.score(ada, 3, self.daily)
        self.score(ada, 2, self.custom)
        self.assertEqual(standings("daily", "all")[0]["total_points"], 3)
        self.assertEqual(standings("custom", "all")[0]["total_points"], 2)
        self.assertEqual(standings("overall", "all")[0]["total_points"], 5)

    def test_this_month_leaves_out_older_attempts(self):
        ada = self.member("ada")
        old = self.score(ada, 3, self.daily)
        PuzzleAttempt.objects.filter(pk=old.pk).update(started_at=timezone.now() - timedelta(days=40))
        self.score(ada, 2, self.custom)
        self.assertEqual(standings("overall", "month")[0]["total_points"], 2)

    def test_counts_solved_clean_and_played(self):
        ada = self.member("ada")
        self.score(ada, 3)
        self.score(ada, 1)
        self.score(ada, 0)
        row = standings("overall", "all")[0]
        self.assertEqual((row["solved_count"], row["clean_count"], row["played_count"]), (2, 1, 3))

    def test_page_lists_members_and_highlights_me(self):
        ada = self.member("ada")
        self.score(ada, 3)
        self.score(self.member("bea"), 2)
        self.client.force_login(ada)
        response = self.client.get(reverse("puzzle_leaderboard"))
        self.assertContains(response, 'class="is-me"', count=1)
        self.assertEqual(response.context["my_row"]["rank"], 1)
        self.assertContains(response, "bea")

    def test_page_is_paginated(self):
        for number in range(30):
            self.score(self.member(f"member{number:02d}"), 1)
        response = self.client.get(reverse("puzzle_leaderboard"), {"page": 2})
        self.assertEqual(len(response.context["page"].object_list), 5)

    def test_reading_the_page_writes_nothing(self):
        self.score(self.member("ada"), 3)
        attempts_before = list(PuzzleAttempt.objects.values_list("id", "points", "solved"))
        self.client.get(reverse("puzzle_leaderboard"), {"board": "daily", "period": "month"})
        self.assertEqual(list(PuzzleAttempt.objects.values_list("id", "points", "solved")), attempts_before)

    def test_unknown_filters_fall_back_to_overall_all_time(self):
        response = self.client.get(reverse("puzzle_leaderboard"), {"board": "nope", "period": "nope"})
        self.assertEqual((response.context["board"], response.context["period"]), ("overall", "all"))

    def test_empty_custom_board_explains_itself(self):
        response = self.client.get(reverse("puzzle_leaderboard"), {"board": "custom"})
        self.assertContains(response, "No custom club puzzles have been published yet.")
