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
        self.assertEqual(parse_time_control("5+60"), (5, 60, 300, "5+60"))
        for bad in ("bad", "0+0", "181+0", "5+61", "5+200", "5-3"):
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

    def test_timeout_sweep_excludes_lichess_games_before_limit(self):
        from .timeouts import finish_match_on_time

        lichess_match = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            start_time=timezone.now() - timedelta(seconds=10),
            current_fen='rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1',
            white_time_ms=1000,
            black_time_ms=600000,
            lichess_game_id='live1234',
            lichess_url='https://lichess.org/live1234',
        )
        local_match = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            start_time=timezone.now() - timedelta(seconds=3),
            current_fen='rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1',
            white_time_ms=1000,
            black_time_ms=600000,
        )

        # Older Lichess match must be excluded BEFORE applying limit=1
        expired = enforce_expired_clocks(limit=1)
        lichess_match.refresh_from_db()
        local_match.refresh_from_db()

        self.assertEqual(expired, 1)
        self.assertEqual(local_match.status, 'END')
        self.assertEqual(local_match.result, '0-1')
        self.assertEqual(local_match.white_time_ms, 0)
        self.assertEqual(lichess_match.status, 'LIVE')
        self.assertEqual(lichess_match.result, '*')
        self.assertEqual(lichess_match.white_time_ms, 1000)

        # Direct call guard must also refuse to finish a Lichess game on time
        self.assertFalse(finish_match_on_time(lichess_match, 'white'))
        lichess_match.refresh_from_db()
        self.assertEqual(lichess_match.status, 'LIVE')
        self.assertEqual(lichess_match.result, '*')

    def test_lobby_api_returns_bounded_payload_shape(self):
        Match.objects.create(player_white=self.white, status='WAIT')
        Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            lichess_game_id='ovdODEHx',
            lichess_url='https://lichess.org/ovdODEHx',
            white_url='https://lichess.org/ovdODEHx?color=white',
            black_url='https://lichess.org/ovdODEHx?color=black',
            time_control='5+3',
        )

        response = Client(HTTP_HOST='localhost').get('/match/api/lobby/data/')
        data = response.json()

        self.assertEqual(response.status_code, 200)
        self.assertTrue(data['success'])
        self.assertIn('counts', data)
        self.assertIn('limits', data)
        self.assertIn('waiting_matches', data)
        self.assertIn('live_matches', data)
        self.assertIn('leaderboard', data)
        self.assertEqual(data['live_matches'][0]['spectate_url'], 'https://lichess.org/ovdODEHx')
        self.assertEqual(data['live_matches'][0]['time_control'], '5+3')

    def test_internal_realtime_endpoints_are_disabled(self):
        client = Client(HTTP_HOST='localhost')
        client.force_login(self.white)

        self.assertEqual(client.post('/match/api/create/').status_code, 410)
        self.assertEqual(client.post('/match/api/queue/join/').status_code, 410)
        self.assertEqual(client.get('/match/api/queue/status/').status_code, 410)

        original = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='END',
            result='1-0',
        )
        self.assertEqual(client.post(f'/match/api/{original.id}/rematch/').status_code, 410)

        live_lichess = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
            lichess_url='https://lichess.org/ovdODEHx',
        )
        redir = client.get(f'/match/{live_lichess.id}/')
        self.assertEqual(redir.status_code, 302)
        self.assertEqual(redir['Location'], 'https://lichess.org/ovdODEHx')

        no_lichess = Match.objects.create(
            player_white=self.white,
            player_black=self.black,
            status='LIVE',
        )
        local_page = client.get(f'/match/{no_lichess.id}/')
        self.assertEqual(local_page.status_code, 200)
        self.assertTemplateUsed(local_page, 'match.html')

        state_res = client.get(f'/match/api/{no_lichess.id}/state/')
        self.assertEqual(state_res.status_code, 200)
        self.assertTrue(state_res.json()['success'])

        pgn_res = client.get(f'/match/api/{no_lichess.id}/pgn/')
        self.assertEqual(pgn_res.status_code, 200)
        self.assertTrue(pgn_res.json()['success'])

        # Lichess matches return 410 on local state/pgn endpoints
        self.assertEqual(client.get(f'/match/api/{live_lichess.id}/state/').status_code, 410)
        self.assertEqual(client.get(f'/match/api/{live_lichess.id}/pgn/').status_code, 410)


@override_settings(ALLOWED_HOSTS=['localhost', 'testserver'])
class LichessChallengeFlowTests(TestCase):
    def setUp(self):
        cache.clear()
        self.alice = User.objects.create_user(username='alice_ch')
        self.bob = User.objects.create_user(username='bob_ch')
        self.carol = User.objects.create_user(username='carol_ch')

    @patch('match.views.create_open_challenge')
    def test_multi_match_challenges_accept_and_spectate(self, mock_open):
        mock_open.side_effect = [
            {
                'ok': True,
                'lichess_game_id': 'game1111',
                'spectate_url': 'https://lichess.org/game1111',
                'white_url': 'https://lichess.org/game1111?color=white',
                'black_url': 'https://lichess.org/game1111?color=black',
                'time_control': '5+3',
            },
            {
                'ok': True,
                'lichess_game_id': 'game2222',
                'spectate_url': 'https://lichess.org/game2222',
                'white_url': 'https://lichess.org/game2222?color=white',
                'black_url': 'https://lichess.org/game2222?color=black',
                'time_control': '10+0',
            },
        ]

        c_alice = Client(HTTP_HOST='localhost')
        c_alice.force_login(self.alice)

        # Alice sends two concurrent challenges
        r1 = c_alice.post(
            f'/match/api/challenge/{self.bob.username}/',
            data=json.dumps({'time_control': '5+3'}),
            content_type='application/json',
        )
        r2 = c_alice.post(
            f'/match/api/challenge/{self.carol.username}/',
            data=json.dumps({'time_control': '10+0'}),
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)

        ch1_id = r1.json()['challenge_id']
        ch2_id = r2.json()['challenge_id']

        c_bob = Client(HTTP_HOST='localhost')
        c_bob.force_login(self.bob)
        acc1 = c_bob.post(f'/match/api/challenge/{ch1_id}/accept/')
        self.assertEqual(acc1.status_code, 200)
        acc1_data = acc1.json()
        self.assertIn('lichess.org/game1111?color=', acc1_data['redirect_url'])
        self.assertEqual(acc1_data['spectate_url'], 'https://lichess.org/game1111')
        self.assertEqual(acc1_data['opponent'], self.alice.display_name)
        self.assertIsNotNone(acc1_data['opponent_rating'])
        self.assertIn(acc1_data['color'], ('white', 'black'))
        self.assertEqual(acc1_data['time_control'], '5+3')

        # Carol accepts while Alice is already in a live match (multi-match allowed)
        c_carol = Client(HTTP_HOST='localhost')
        c_carol.force_login(self.carol)
        acc2 = c_carol.post(f'/match/api/challenge/{ch2_id}/accept/')
        self.assertEqual(acc2.status_code, 200)
        self.assertIn('lichess.org/game2222?color=', acc2.json()['redirect_url'])

        # Alice receives both notifications via challenge_status polling
        poll = c_alice.get('/match/api/challenges/status/').json()
        self.assertTrue(poll['matched'])
        self.assertEqual(len(poll['matches']), 2)
        self.assertEqual(poll['opponent'], self.bob.display_name)
        self.assertIsNotNone(poll['opponent_rating'])
        self.assertIn(poll['color'], ('white', 'black'))
        self.assertEqual(poll['time_control'], '5+3')

        # Both matches appear in live_matches with spectator links
        lobby = Client(HTTP_HOST='localhost').get('/match/api/lobby/data/').json()
        spectate_urls = {m['spectate_url'] for m in lobby['live_matches']}
        self.assertIn('https://lichess.org/game1111', spectate_urls)
        self.assertIn('https://lichess.org/game2222', spectate_urls)

    @patch('match.views.create_open_challenge')
    def test_accept_keeps_challenge_pending_when_lichess_fails(self, mock_open):
        mock_open.return_value = {'ok': False, 'error': 'unavailable', 'message': 'Lichess down'}

        c_alice = Client(HTTP_HOST='localhost')
        c_alice.force_login(self.alice)
        res = c_alice.post(
            f'/match/api/challenge/{self.bob.username}/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        )
        ch_id = res.json()['challenge_id']

        c_bob = Client(HTTP_HOST='localhost')
        c_bob.force_login(self.bob)
        acc = c_bob.post(f'/match/api/challenge/{ch_id}/accept/')
        self.assertEqual(acc.status_code, 502)

        # Challenge should still be pending in list_challenges
        pending = c_bob.get('/match/api/challenges/').json()['incoming']
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]['time_control'], '3+2')

    @patch('match.views.fetch_game_status')
    def test_sync_marks_finished_lichess_match_ended(self, mock_status):
        from tournaments.models import Tournament, TournamentMatch
        from .views import sync_live_lichess_matches

        tournament = Tournament.objects.create(
            name='Sync Test Cup',
            start_date=timezone.now().date(),
            mode='ONLINE',
        )
        match = Match.objects.create(
            player_white=self.alice,
            player_black=self.bob,
            status='LIVE',
            lichess_game_id='done1234',
            lichess_url='https://lichess.org/done1234',
        )
        pairing = TournamentMatch.objects.create(
            tournament=tournament,
            round_number=1,
            player1=self.alice,
            player2=self.bob,
            white_player=self.alice,
            live_match=match,
            result='PENDING',
        )
        mock_status.return_value = {
            'ok': True,
            'is_live': False,
            'is_finished': True,
            'is_aborted': False,
            'result': '0-1',
        }
        updated = sync_live_lichess_matches(force=True)
        self.assertEqual(updated, 1)
        match.refresh_from_db()
        pairing.refresh_from_db()
        self.assertEqual(match.status, 'END')
        self.assertEqual(match.result, '0-1')
        self.assertEqual(pairing.result, 'PLAYER2')

    @patch('match.views.create_open_challenge')
    def test_open_play_creates_then_matches_same_time_control_with_opposite_color(self, mock_open):
        mock_open.return_value = {
            'ok': True,
            'lichess_game_id': 'open3201',
            'spectate_url': 'https://lichess.org/open3201',
            'white_url': 'https://lichess.org/open3201?color=white',
            'black_url': 'https://lichess.org/open3201?color=black',
            'time_control': '3+2',
        }

        c_alice = Client(HTTP_HOST='localhost')
        c_alice.force_login(self.alice)
        first = c_alice.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        )
        self.assertEqual(first.status_code, 200)
        d1 = first.json()
        self.assertTrue(d1['success'])
        self.assertFalse(d1['matched'])
        self.assertEqual(d1['color'], 'white')
        self.assertEqual(d1['play_url'], 'https://lichess.org/open3201?color=white')
        self.assertEqual(d1['spectate_url'], 'https://lichess.org/open3201')

        # Same user clicking 3+2 again reuses their waiting game instead of self-matching
        repeat = c_alice.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        )
        self.assertEqual(repeat.status_code, 200)
        self.assertTrue(repeat.json()['reused'])
        self.assertEqual(repeat.json()['play_url'], d1['play_url'])

        # Second player clicking 3+2 gets matched into the SAME game with the OPPOSITE color
        c_bob = Client(HTTP_HOST='localhost')
        c_bob.force_login(self.bob)
        second = c_bob.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        )
        self.assertEqual(second.status_code, 200)
        d2 = second.json()
        self.assertTrue(d2['success'])
        self.assertTrue(d2['matched'])
        self.assertEqual(d2['lichess_game_id'], 'open3201')
        self.assertEqual(d2['color'], 'black')
        self.assertEqual(d2['play_url'], 'https://lichess.org/open3201?color=black')
        self.assertEqual(mock_open.call_count, 1)

        match_obj = Match.objects.get(pk=d1['match_id'])
        self.assertEqual(match_obj.status, 'LIVE')
        self.assertEqual(match_obj.player_white, self.alice)
        self.assertEqual(match_obj.player_black, self.bob)

    @patch('match.views.create_open_challenge')
    def test_open_play_custom_clock_color_join_by_id_and_cancel(self, mock_open):
        mock_open.return_value = {
            'ok': True,
            'lichess_game_id': 'cust7401',
            'spectate_url': 'https://lichess.org/cust7401',
            'white_url': 'https://lichess.org/cust7401?color=white',
            'black_url': 'https://lichess.org/cust7401?color=black',
            'time_control': '7+4',
        }

        c_alice = Client(HTTP_HOST='localhost')
        c_alice.force_login(self.alice)
        created = c_alice.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '7+4', 'color': 'black', 'create_only': True}),
            content_type='application/json',
        )
        self.assertEqual(created.status_code, 200)
        cd = created.json()
        self.assertEqual(cd['color'], 'black')
        self.assertEqual(cd['category'], 'Rapid')
        self.assertEqual(cd['play_url'], 'https://lichess.org/cust7401?color=black')
        mid = cd['match_id']

        # Lobby marks it is_mine for Alice, and not is_mine for Bob
        alice_wait = c_alice.get('/match/api/lobby/data/').json()['waiting_matches']
        self.assertTrue(alice_wait[0]['is_mine'])
        self.assertEqual(alice_wait[0]['open_color'], 'white')

        c_bob = Client(HTTP_HOST='localhost')
        c_bob.force_login(self.bob)
        bob_wait = c_bob.get('/match/api/lobby/data/').json()['waiting_matches']
        self.assertFalse(bob_wait[0]['is_mine'])

        # Non-owner cannot cancel
        self.assertEqual(c_bob.post(f'/match/api/open-play/{mid}/cancel/').status_code, 403)

        # Bob joins by specific match_id -> gets White (opposite of Alice's Black)
        joined = c_bob.post(
            '/match/api/open-play/',
            data=json.dumps({'match_id': mid}),
            content_type='application/json',
        )
        self.assertEqual(joined.status_code, 200)
        jd = joined.json()
        self.assertTrue(jd['matched'])
        self.assertEqual(jd['color'], 'white')
        self.assertEqual(jd['play_url'], 'https://lichess.org/cust7401?color=white')

        # Create another seek and verify owner can cancel
        mock_open.return_value = {
            'ok': True,
            'lichess_game_id': 'canc9999',
            'spectate_url': 'https://lichess.org/canc9999',
            'white_url': 'https://lichess.org/canc9999?color=white',
            'black_url': 'https://lichess.org/canc9999?color=black',
            'time_control': '5+3',
        }
        c2 = c_alice.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '5+3', 'create_only': True}),
            content_type='application/json',
        ).json()
        cancel_res = c_alice.post(f'/match/api/open-play/{c2["match_id"]}/cancel/')
        self.assertEqual(cancel_res.status_code, 200)
        self.assertFalse(Match.objects.filter(pk=c2['match_id']).exists())

    @patch('match.views.create_open_challenge')
    def test_guest_creator_black_color_persists_on_reopen_and_join(self, mock_open):
        mock_open.return_value = {
            'ok': True,
            'lichess_game_id': 'guestblk',
            'spectate_url': 'https://lichess.org/guestblk',
            'white_url': 'https://lichess.org/guestblk?color=white',
            'black_url': 'https://lichess.org/guestblk?color=black',
            'time_control': '3+2',
        }

        guest1 = Client(HTTP_HOST='localhost')
        created = guest1.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2', 'color': 'black', 'create_only': True}),
            content_type='application/json',
        )
        self.assertEqual(created.status_code, 200)
        cd = created.json()
        self.assertEqual(cd['color'], 'black')
        self.assertEqual(cd['play_url'], 'https://lichess.org/guestblk?color=black')

        # Lobby shows guest1 owns it as Black and open seat is White
        g1_wait = guest1.get('/match/api/lobby/data/').json()['waiting_matches'][0]
        self.assertTrue(g1_wait['is_mine'])
        self.assertEqual(g1_wait['my_color'], 'black')
        self.assertEqual(g1_wait['open_color'], 'white')
        self.assertEqual(g1_wait['my_play_url'], 'https://lichess.org/guestblk?color=black')

        # Reopening same seek by guest1 keeps Black (not flipped to White)
        reopen = guest1.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        ).json()
        self.assertTrue(reopen['reused'])
        self.assertEqual(reopen['color'], 'black')
        self.assertEqual(reopen['play_url'], 'https://lichess.org/guestblk?color=black')

        reopen_by_id = guest1.post(
            '/match/api/open-play/',
            data=json.dumps({'match_id': cd['match_id']}),
            content_type='application/json',
        ).json()
        self.assertTrue(reopen_by_id['reused'])
        self.assertEqual(reopen_by_id['color'], 'black')

        # Second guest joining gets White (opposite of creator's Black)
        guest2 = Client(HTTP_HOST='localhost')
        joined = guest2.post(
            '/match/api/open-play/',
            data=json.dumps({'time_control': '3+2'}),
            content_type='application/json',
        ).json()
        self.assertTrue(joined['matched'])
        self.assertEqual(joined['color'], 'white')
        self.assertEqual(joined['play_url'], 'https://lichess.org/guestblk?color=white')
