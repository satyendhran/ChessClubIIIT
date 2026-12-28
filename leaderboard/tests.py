from concurrent.futures import ThreadPoolExecutor

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.models import UserProfile
from accounts.rankings import CLUB_RANKING_ORDER, iter_ranked_profiles
from match.models import Match
from match.services import update_ratings

User = get_user_model()


@override_settings(ALLOWED_HOSTS=["localhost", "testserver"], SECURE_SSL_REDIRECT=False)
class LeaderboardTests(TestCase):
    def setUp(self):
        self.alice = User.objects.create_user(username="alice", password="pw")
        self.bob = User.objects.create_user(username="bob", password="pw")
        self.charlie = User.objects.create_user(username="charlie", password="pw")
        self.dave = User.objects.create_user(username="dave", password="pw")

    def test_get_leaderboard_is_read_only_and_uses_single_query(self):
        self.alice.profile.rating = 1800
        self.alice.profile.save()
        self.bob.profile.rating = 1600
        self.bob.profile.save()
        UserProfile.objects.update(rank=0, last_rank=0)

        url = reverse("leaderboard")
        with self.assertNumQueries(1):
            resp1 = self.client.get(url)
        with self.assertNumQueries(1):
            resp2 = self.client.get(url)

        self.assertEqual(resp1.status_code, 200)
        self.assertEqual(resp2.status_code, 200)
        self.alice.profile.refresh_from_db()
        self.bob.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.rank, 0)
        self.assertEqual(self.alice.profile.last_rank, 0)
        self.assertEqual(self.bob.profile.rank, 0)
        self.assertEqual(self.bob.profile.last_rank, 0)

        entries1 = [(e["user"].username, e["current_rank"], e["rank_change"]) for e in resp1.context["leaderboard"]]
        entries2 = [(e["user"].username, e["current_rank"], e["rank_change"]) for e in resp2.context["leaderboard"]]
        self.assertEqual(entries1, [("alice", 1, 0), ("bob", 2, 0), ("charlie", 3, 0), ("dave", 3, 0)])
        self.assertEqual(entries1, entries2)

    def test_tie_break_rule_and_competition_ranking(self):
        self.charlie.profile.rating = 1800
        self.charlie.profile.save()
        self.alice.profile.rating = 1800
        self.alice.profile.save()
        self.dave.profile.rating = 1500
        self.dave.profile.save()
        self.bob.profile.rating = 1500
        self.bob.profile.save()

        response = self.client.get(reverse("leaderboard"))
        self.assertEqual(response.status_code, 200)
        entries = [(e["user"].username, e["current_rank"]) for e in response.context["leaderboard"]]
        self.assertEqual(
            entries,
            [("alice", 1), ("charlie", 1), ("bob", 3), ("dave", 3)],
        )

    def test_repeat_reads_preserve_rank_change_indicators(self):
        self.alice.profile.rating = 1800
        self.alice.profile.save()
        self.bob.profile.rating = 1700
        self.bob.profile.save()
        self.bob.profile.rating = 1900
        self.bob.profile.save()

        url = reverse("leaderboard")
        first = self.client.get(url).context["leaderboard"]
        second = self.client.get(url).context["leaderboard"]

        self.assertEqual(
            [(e["user"].username, e["current_rank"], e["rank_change"], e["moved_up"], e["moved_down"], e["rating_change"]) for e in first],
            [
                ("bob", 1, 1, True, False, 200),
                ("alice", 2, -1, False, True, 1200),
                ("charlie", 3, -1, False, True, 0),
                ("dave", 3, -1, False, True, 0),
            ],
        )
        self.assertEqual(
            [(e["user"].username, e["current_rank"], e["rank_change"], e["moved_up"], e["moved_down"], e["rating_change"]) for e in second],
            [(e["user"].username, e["current_rank"], e["rank_change"], e["moved_up"], e["moved_down"], e["rating_change"]) for e in first],
        )

    def test_non_rating_profile_save_does_not_overwrite_rank_history(self):
        self.alice.profile.rating = 1800
        self.alice.profile.save()
        self.bob.profile.rating = 1700
        self.bob.profile.save()
        self.bob.profile.rating = 1900
        self.bob.profile.save()

        self.bob.profile.refresh_from_db()
        self.assertEqual((self.bob.profile.rank, self.bob.profile.last_rank), (1, 2))

        self.bob.profile.lichess = "BobLichess"
        self.bob.profile.save(update_fields=["lichess"])
        self.bob.profile.refresh_from_db()
        self.assertEqual((self.bob.profile.rank, self.bob.profile.last_rank), (1, 2))

    def test_match_rating_update_recalculates_ranks_once_atomically(self):
        self.alice.profile.rating = 1800
        self.alice.profile.save()
        self.bob.profile.rating = 1790
        self.bob.profile.save()

        self.alice.profile.refresh_from_db()
        self.bob.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.rank, 1)
        self.assertEqual(self.bob.profile.rank, 2)

        match = Match.objects.create(
            player_white=self.bob,
            player_black=self.alice,
            status="END",
            result="1-0",
            is_rated=True,
        )
        result = update_ratings(match)
        self.assertIsNotNone(result)

        self.alice.profile.refresh_from_db()
        self.bob.profile.refresh_from_db()
        self.assertGreater(self.bob.profile.rating, self.alice.profile.rating)
        self.assertEqual((self.bob.profile.rank, self.bob.profile.last_rank), (1, 2))
        self.assertEqual((self.alice.profile.rank, self.alice.profile.last_rank), (2, 1))

        # Idempotent second call does nothing
        self.assertIsNone(update_ratings(match))


@override_settings(ALLOWED_HOSTS=["localhost", "testserver"], SECURE_SSL_REDIRECT=False)
class LeaderboardConcurrencyTests(TransactionTestCase):
    def setUp(self):
        self.players = [
            User.objects.create_user(username=f"p{i}", password="pw")
            for i in range(6)
        ]
        for idx, user in enumerate(self.players):
            user.profile.rating = 1500 + idx * 20
            user.profile.save()

    def test_concurrent_score_changes_and_reads_remain_consistent(self):
        matches = [
            Match.objects.create(
                player_white=self.players[0],
                player_black=self.players[1],
                status="END",
                result="1-0",
                is_rated=True,
            ),
            Match.objects.create(
                player_white=self.players[2],
                player_black=self.players[3],
                status="END",
                result="0-1",
                is_rated=True,
            ),
            Match.objects.create(
                player_white=self.players[4],
                player_black=self.players[5],
                status="END",
                result="1/2-1/2",
                is_rated=True,
            ),
        ]

        def apply_match(m):
            connections.close_all()
            try:
                update_ratings(m)
            finally:
                connections.close_all()

        def read_board(_):
            connections.close_all()
            try:
                resp = self.client.get(reverse("leaderboard"))
                return resp.status_code, [
                    (e["user"].username, e["current_rank"])
                    for e in resp.context["leaderboard"]
                ]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=3) as pool:
            write_futures = [pool.submit(apply_match, m) for m in matches]
            for f in write_futures:
                f.result()

        ordered = list(UserProfile.objects.select_related("user").order_by(*CLUB_RANKING_ORDER))
        expected = [(p.user.username, rank) for p, rank in iter_ranked_profiles(ordered)]
        actual_persisted = [(p.user.username, p.rank) for p in ordered]
        self.assertEqual(actual_persisted, expected)

        with ThreadPoolExecutor(max_workers=6) as pool:
            read_results = [f.result() for f in [pool.submit(read_board, i) for i in range(6)]]

        for status_code, entries in read_results:
            self.assertEqual(status_code, 200)
            self.assertEqual(entries, expected)
