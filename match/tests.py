import io
import json
from datetime import timedelta
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from IIITChessClub.lichess import (
    build_challenge_friend_url,
    build_computer_url,
    build_spectate_url,
    create_open_challenge,
    fetch_game_status,
    get_direct_play_options,
    is_valid_game_id,
    parse_time_control,
)

from .color_balancer import assign_colors_with_reason, get_player_color_stats
from .models import Match, MatchMove
from .timeouts import enforce_expired_clocks


class _MockHTTPResponse:
    def __init__(self, payload):
        self._bytes = payload if isinstance(payload, (bytes, bytearray)) else json.dumps(payload).encode("utf-8")

    def read(self, size=-1):
        return self._bytes if size < 0 else self._bytes[:size]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class SharedLichessClientTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_parse_time_control_and_url_builders(self):
        self.assertEqual(parse_time_control("5+3"), (5, 3, 300, "5+3"))
        self.assertEqual(parse_time_control(" 10+0 "), (10, 0, 600, "10+0"))
        for bad in ("bad", "0+0", "181+0", "5+200", "5-3"):
            with self.assertRaises(ValueError):
                parse_time_control(bad)

        self.assertTrue(is_valid_game_id("ovdODEHx"))
        self.assertFalse(is_valid_game_id("../bad"))
        self.assertEqual(build_spectate_url("ovdODEHx"), "https://lichess.org/ovdODEHx")
        self.assertEqual(build_challenge_friend_url("3+2"), "https://lichess.org/?time=3&increment=2#friend")
        self.assertEqual(build_computer_url("15+10"), "https://lichess.org/?time=15&increment=10#ai")

        options = get_direct_play_options()
        self.assertTrue(len(options["time_controls"]) >= 6)
        self.assertTrue(len(options["modes"]) >= 4)

    @patch("IIITChessClub.lichess.urlopen")
    def test_create_open_challenge_returns_canonical_urls(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse({
            "challenge": {
                "id": "ovdODEHx",
                "url": "https://evil.example/phish",
                "speed": "blitz",
                "rated": False,
                "timeControl": {"type": "clock", "limit": 300, "increment": 3, "show": "5+3"},
            },
            "urlWhite": "https://evil.example/w",
            "urlBlack": "https://evil.example/b",
        })

        result = create_open_challenge(300, 3, rated=False, name="Club Match")
        self.assertTrue(result["ok"])
        self.assertEqual(result["lichess_game_id"], "ovdODEHx")
        self.assertEqual(result["spectate_url"], "https://lichess.org/ovdODEHx")
        self.assertEqual(result["white_url"], "https://lichess.org/ovdODEHx?color=white")
        self.assertEqual(result["black_url"], "https://lichess.org/ovdODEHx?color=black")
        self.assertEqual(result["time_control"], "5+3")

    @patch("IIITChessClub.lichess.urlopen")
    def test_fetch_game_status_caches_and_handles_errors(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse({
            "id": "ovdODEHx",
            "status": "mate",
            "winner": "white",
        })

        first = fetch_game_status("ovdODEHx")
        second = fetch_game_status("ovdODEHx")
        self.assertTrue(first["ok"])
        self.assertTrue(first["is_finished"])
        self.assertFalse(first["is_live"])
        self.assertEqual(first["result"], "1-0")
        self.assertEqual(second["winner"], "white")
        self.assertEqual(mock_urlopen.call_count, 1)

        cache.clear()
        mock_urlopen.side_effect = HTTPError(
            url="https://lichess.org/game/export/abcd1234",
            code=429,
            msg="Too Many Requests",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        with self.assertLogs("IIITChessClub.lichess", level="WARNING"):
            limited = fetch_game_status("abcd1234")
        self.assertFalse(limited["ok"])
        self.assertEqual(limited["error"], "rate_limited")

        cache.clear()
        mock_urlopen.side_effect = URLError("offline")
        with self.assertLogs("IIITChessClub.lichess", level="WARNING"):
            offline = fetch_game_status("wxyz5678")
        self.assertFalse(offline["ok"])
        self.assertEqual(offline["error"], "unavailable")

        bad = fetch_game_status("../bad")
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "invalid_game_id")


class ColorBalancerTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username="alice_cb")
        self.bob = User.objects.create_user(username="bob_cb")
        self.charlie = User.objects.create_user(username="charlie_cb")

    def _create_match(self, white, black, result="*", minutes_ago=10):
        return Match.objects.create(
            player_white=white,
            player_black=black,
            status="END" if result != "*" else "LIVE",
            result=result,
            start_time=timezone.now() - timedelta(minutes=minutes_ago),
        )

    def test_both_new_players_uses_random_edge_case(self):
        import random

        res = assign_colors_with_reason(self.alice, self.bob, rng=random.Random(1))
        self.assertEqual(res["reason"], "new_players_random")
        self.assertEqual({res["white"].id, res["black"].id}, {self.alice.id, self.bob.id})

    def test_newcomer_vs_veteran_honors_veteran_balance(self):
        # Bob has played 2 games as White, 0 as Black -> Bob should get Black
        self._create_match(self.bob, self.charlie, result="1-0", minutes_ago=20)
        self._create_match(self.bob, self.charlie, result="0-1", minutes_ago=10)

        res = assign_colors_with_reason(self.alice, self.bob)
        self.assertEqual(res["reason"], "veteran_color_balance")
        self.assertEqual(res["white"], self.alice)
        self.assertEqual(res["black"], self.bob)

    def test_early_games_alternate_and_ignore_win_rate(self):
        # Alice played 1 White (won), 1 Black (lost). Last game was Black.
        # Bob played 1 Black (won), 1 White (lost). Last game was White.
        self._create_match(self.alice, self.charlie, result="1-0", minutes_ago=30)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=10)

        self._create_match(self.charlie, self.bob, result="0-1", minutes_ago=30)
        self._create_match(self.bob, self.charlie, result="0-1", minutes_ago=10)

        res = assign_colors_with_reason(self.alice, self.bob)
        self.assertEqual(res["reason"], "alternation")
        self.assertEqual(res["white"], self.alice)
        self.assertEqual(res["black"], self.bob)

    def test_early_games_tied_skips_win_rate_skew(self):
        # Both have < 3 games, same balance (0), same last color (white)
        self._create_match(self.charlie, self.alice, result="0-1", minutes_ago=30)
        self._create_match(self.alice, self.charlie, result="1-0", minutes_ago=10)

        self._create_match(self.charlie, self.bob, result="1-0", minutes_ago=30)
        self._create_match(self.bob, self.charlie, result="0-1", minutes_ago=10)

        import random

        res = assign_colors_with_reason(self.alice, self.bob, rng=random.Random(2))
        self.assertEqual(res["reason"], "early_games_random")

    def test_color_count_balance_takes_priority(self):
        # Alice played 3 Black, 1 White (balance -2)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=40)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=30)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=20)
        self._create_match(self.alice, self.charlie, result="1-0", minutes_ago=10)

        # Bob played 2 White, 2 Black (balance 0)
        self._create_match(self.bob, self.charlie, result="1-0", minutes_ago=40)
        self._create_match(self.bob, self.charlie, result="1-0", minutes_ago=30)
        self._create_match(self.charlie, self.bob, result="1-0", minutes_ago=20)
        self._create_match(self.charlie, self.bob, result="1-0", minutes_ago=10)

        res = assign_colors_with_reason(self.alice, self.bob)
        self.assertEqual(res["reason"], "color_count_balance")
        self.assertEqual(res["white"], self.alice)
        self.assertEqual(res["black"], self.bob)

    def test_experienced_players_use_win_rate_balance_on_tie(self):
        # Alice: 2W (2 wins -> 100%), 2B (0 wins -> 0%), last=black -> win_rate_bias = +1.0
        self._create_match(self.alice, self.charlie, result="1-0", minutes_ago=40)
        self._create_match(self.alice, self.charlie, result="1-0", minutes_ago=30)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=20)
        self._create_match(self.charlie, self.alice, result="1-0", minutes_ago=10)

        # Bob: 2W (0 wins -> 0%), 2B (2 wins -> 100%), last=black -> win_rate_bias = -1.0
        self._create_match(self.bob, self.charlie, result="0-1", minutes_ago=40)
        self._create_match(self.bob, self.charlie, result="0-1", minutes_ago=30)
        self._create_match(self.charlie, self.bob, result="0-1", minutes_ago=20)
        self._create_match(self.charlie, self.bob, result="0-1", minutes_ago=10)

        stats_a = get_player_color_stats(self.alice)
        stats_b = get_player_color_stats(self.bob)
        self.assertEqual(stats_a.white_wins, 2)
        self.assertEqual(stats_b.black_wins, 2)

        res = assign_colors_with_reason(self.alice, self.bob)
        self.assertEqual(res["reason"], "win_rate_balance")
        self.assertEqual(res["white"], self.bob)
        self.assertEqual(res["black"], self.alice)


User = get_user_model()


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class MatchCoreTests(TestCase):
    def setUp(self):
        self.white = User.objects.create_user(username='white_player')
        self.black = User.objects.create_user(username='black_player')

    def test_join_resets_live_start_time(self):
        match = Match.objects.create(
            player_white=self.white,
            status='WAIT',
            white_time_ms=600000,
            black_time_ms=600000,
        )
        Match.objects.filter(pk=match.pk).update(start_time=timezone.now() - timedelta(minutes=5))
        match.refresh_from_db()

        color = match.join_as_player(self.black)
        clock = match.effective_clock_state()

        self.assertEqual(color, 'black')
        self.assertEqual(match.status, 'LIVE')
        self.assertGreater(match.start_time, timezone.now() - timedelta(seconds=5))
        self.assertGreater(clock['white_time_ms'], 595000)

    def test_add_move_persists_queryable_move_row_and_updates_clock_reference(self):
        match = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            start_time=timezone.now() - timedelta(seconds=5),
            white_time_ms=600000,
            black_time_ms=600000,
        )

        match.add_move(
            move_san='e4',
            move_from='e2',
            move_to='e4',
            fen='rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1',
            moving_color='white',
            move_uci='e2e4',
        )

        self.assertEqual(MatchMove.objects.filter(match=match).count(), 1)
        move = MatchMove.objects.get(match=match)
        self.assertEqual(move.move_number, 1)
        self.assertEqual(move.san, 'e4')
        self.assertEqual(move.uci, 'e2e4')
        match.refresh_from_db()
        self.assertIsNotNone(match.last_move_at)
        self.assertLess(match.white_time_ms, 600000)

    def test_server_side_timeout_enforcement_ends_expired_game(self):
        match = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            start_time=timezone.now() - timedelta(seconds=3),
            current_fen='rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1',
            white_time_ms=1000,
            black_time_ms=600000,
        )

        expired = enforce_expired_clocks(limit=10)
        match.refresh_from_db()

        self.assertEqual(expired, 1)
        self.assertEqual(match.status, 'END')
        self.assertEqual(match.result, '0-1')
        self.assertEqual(match.white_time_ms, 0)

    def test_lobby_api_returns_bounded_payload_shape(self):
        Match.objects.create(player_white=self.white, status='WAIT')
        Match.objects.create(player_white=self.white, player_black=self.black, status='LIVE')

        response = Client(HTTP_HOST='localhost').get('/match/api/lobby/data/')
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(data['success'])
        self.assertIn('counts', data)
        self.assertIn('limits', data)
        self.assertIn('waiting_matches', data)
        self.assertIn('live_matches', data)

    def test_rematch_creates_reversed_live_game_for_original_player(self):
        original = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='END',
            result='1-0',
            white_time_ms=300000,
            black_time_ms=240000,
            increment_ms=2000,
            is_rated=False,
        )
        client = Client(HTTP_HOST='localhost')
        client.force_login(self.white)

        response = client.post(f'/match/api/{original.id}/rematch/')
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(data['success'])
        rematch = Match.objects.get(pk=data['match_id'])
        self.assertEqual(rematch.status, 'LIVE')
        self.assertEqual(rematch.player_white, self.black)
        self.assertEqual(rematch.player_black, self.white)
        self.assertEqual(rematch.white_time_ms, original.black_time_ms)
        self.assertEqual(rematch.black_time_ms, original.white_time_ms)
        self.assertEqual(rematch.increment_ms, original.increment_ms)
        self.assertFalse(rematch.is_rated)
