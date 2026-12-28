import io
import json
import re
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.lichess import (
    can_manual_refresh,
    fetch_lichess_profile,
    format_play_time,
    invalidate_lichess_cache,
    normalize_lichess_payload,
    normalize_lichess_username,
)

User = get_user_model()


def _sample_lichess_payload(**overrides):
    data = {
        "id": "drnykterstein",
        "username": "DrNykterstein",
        "title": "GM",
        "patron": True,
        "verified": True,
        "disabled": False,
        "tosViolation": False,
        "createdAt": 1290415680000,
        "seenAt": 1700000000000,
        "playTime": {"total": 75600, "tv": 1200},
        "perfs": {
            "bullet": {"games": 100, "rating": 3200, "rd": 45, "prog": 15, "prov": False},
            "blitz": {"games": 250, "rating": 3100, "rd": 45, "prog": -8, "prov": False},
            "rapid": {"games": 4, "rating": 2800, "rd": 120, "prog": 20, "prov": True},
            "classical": {"games": 0, "rating": 1500, "rd": 500, "prog": 0, "prov": True},
            "puzzle": {"games": 90, "rating": 2700, "rd": 55, "prog": 5, "prov": False},
        },
        "count": {
            "all": 354,
            "rated": 300,
            "win": 280,
            "loss": 50,
            "draw": 24,
            "playing": 1,
        },
        "profile": {
            "bio": "Club player <script>alert(1)</script>",
            "location": "Hyderabad",
            "flag": "IN",
            "fideRating": 2830,
        },
    }
    data.update(overrides)
    return data


class _MockHTTPResponse:
    def __init__(self, raw_bytes):
        if not isinstance(raw_bytes, (bytes, bytearray)):
            raw_bytes = json.dumps(raw_bytes).encode("utf-8")
        self._bytes = raw_bytes

    def read(self, size=-1):
        return self._bytes if size < 0 else self._bytes[:size]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class LichessServiceTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_normalize_lichess_username_valid_inputs(self):
        self.assertIsNone(normalize_lichess_username(""))
        self.assertIsNone(normalize_lichess_username("   "))
        self.assertIsNone(normalize_lichess_username(None))
        self.assertEqual(normalize_lichess_username("DrNykterstein"), "DrNykterstein")
        self.assertEqual(normalize_lichess_username("@DrNykterstein"), "DrNykterstein")
        self.assertEqual(
            normalize_lichess_username("https://lichess.org/@/Dr_Nyk-12"),
            "Dr_Nyk-12",
        )
        self.assertEqual(
            normalize_lichess_username("http://www.lichess.org/@/Alice99/?tab=games"),
            "Alice99",
        )
        self.assertEqual(
            normalize_lichess_username("lichess.org/@/Bob_123"),
            "Bob_123",
        )

    def test_normalize_lichess_username_rejects_invalid_inputs(self):
        for bad in (
            "a",
            "-badstart",
            "badend_",
            "bad user",
            "../admin",
            "https://evil.example/@/alice",
            "https://lichess.org/alice",
            "https://lichess.org/@/alice/extra",
            "ftp://lichess.org/@/alice",
            "x" * 31,
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                normalize_lichess_username(bad)

    def test_format_play_time(self):
        self.assertIsNone(format_play_time(0))
        self.assertIsNone(format_play_time(-10))
        self.assertEqual(format_play_time(30), "1m")
        self.assertEqual(format_play_time(3660), "1h 1m")
        self.assertEqual(format_play_time(90000), "1d 1h")

    def test_normalize_lichess_payload_filters_invalid_and_zero_game_fields(self):
        payload = _sample_lichess_payload(
            profile={
                "bio": "x" * 350,
                "location": "Hyderabad",
                "flag": "IN",
                "fideRating": True,  # bool must not pass as int
            }
        )
        payload["perfs"]["correspondence"] = {
            "games": True,
            "rating": 2000,
            "prog": 5,
        }
        payload["count"]["win"] = True
        payload["url"] = "https://evil.example/phish"

        result = normalize_lichess_payload(payload, "fallback")
        self.assertTrue(result["ok"])
        self.assertEqual(result["username"], "DrNykterstein")
        self.assertEqual(result["title"], "GM")
        self.assertTrue(result["patron"])
        # Always constructed from validated username, never trusting external url field
        self.assertEqual(result["profile_url"], "https://lichess.org/@/DrNykterstein")
        keys = [item["key"] for item in result["ratings"]]
        self.assertEqual(keys, ["bullet", "blitz", "rapid", "puzzle"])
        self.assertEqual(result["stats"]["total_games"], 354)
        self.assertEqual(result["stats"]["wins"], 0)
        self.assertEqual(result["stats"]["play_time"], "21h 0m")
        self.assertIsNone(result["bio_info"]["fide_rating"])
        self.assertEqual(result["bio_info"]["location"], "Hyderabad")
        self.assertLessEqual(len(result["bio_info"]["bio"]), 300)
        self.assertTrue(result["bio_info"]["bio"].endswith("..."))

    def test_normalize_lichess_payload_rejects_non_dict(self):
        with self.assertRaises(ValueError):
            normalize_lichess_payload(["not", "a", "dict"], "alice")

    @patch("accounts.lichess.urlopen")
    def test_fetch_lichess_profile_caches_and_tracks_cooldown(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse(_sample_lichess_payload())

        first = fetch_lichess_profile("drnykterstein")
        second = fetch_lichess_profile("DrNykterstein")
        self.assertTrue(first["ok"])
        self.assertEqual(first["username"], "DrNykterstein")
        self.assertEqual(second["username"], "DrNykterstein")
        self.assertEqual(mock_urlopen.call_count, 1)
        self.assertTrue(can_manual_refresh("drnykterstein"))

        third = fetch_lichess_profile("drnykterstein", force_refresh=True)
        self.assertTrue(third["ok"])
        self.assertEqual(mock_urlopen.call_count, 2)
        self.assertFalse(can_manual_refresh("drnykterstein"))

        invalidate_lichess_cache("DrNykterstein")
        fetch_lichess_profile("drnykterstein")
        self.assertEqual(mock_urlopen.call_count, 3)

    @patch("accounts.lichess.urlopen")
    def test_fetch_lichess_profile_invalid_username_skips_network(self, mock_urlopen):
        result = fetch_lichess_profile("../bad")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "invalid_username")
        self.assertEqual(mock_urlopen.call_count, 0)

    @patch("accounts.lichess.urlopen")
    def test_fetch_lichess_profile_caches_404_and_handles_http_errors(self, mock_urlopen):
        mock_urlopen.side_effect = HTTPError(
            url="https://lichess.org/api/user/missing",
            code=404,
            msg="Not Found",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        first_404 = fetch_lichess_profile("missing")
        second_404 = fetch_lichess_profile("missing")
        self.assertFalse(first_404["ok"])
        self.assertEqual(first_404["error"], "not_found")
        self.assertEqual(second_404["error"], "not_found")
        self.assertEqual(mock_urlopen.call_count, 1)

        cache.clear()
        mock_urlopen.side_effect = HTTPError(
            url="https://lichess.org/api/user/limited",
            code=429,
            msg="Too Many Requests",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        with self.assertLogs("accounts.lichess", level="WARNING"):
            rate_limited = fetch_lichess_profile("limited")
        self.assertFalse(rate_limited["ok"])
        self.assertEqual(rate_limited["error"], "rate_limited")

        cache.clear()
        mock_urlopen.side_effect = HTTPError(
            url="https://lichess.org/api/user/broken",
            code=503,
            msg="Service Unavailable",
            hdrs=None,
            fp=io.BytesIO(b""),
        )
        with self.assertLogs("accounts.lichess", level="WARNING"):
            server_err = fetch_lichess_profile("broken")
        self.assertFalse(server_err["ok"])
        self.assertEqual(server_err["error"], "unavailable")

        cache.clear()
        mock_urlopen.side_effect = URLError("offline")
        with self.assertLogs("accounts.lichess", level="WARNING"):
            offline = fetch_lichess_profile("offline")
        self.assertFalse(offline["ok"])
        self.assertEqual(offline["error"], "unavailable")

        cache.clear()
        mock_urlopen.side_effect = TimeoutError("timed out")
        with self.assertLogs("accounts.lichess", level="WARNING"):
            timed_out = fetch_lichess_profile("timeoutuser")
        self.assertFalse(timed_out["ok"])
        self.assertEqual(timed_out["error"], "unavailable")

    @patch("accounts.lichess.urlopen")
    def test_fetch_lichess_profile_handles_malformed_and_non_dict_json(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse(b"{not-json")
        with self.assertLogs("accounts.lichess", level="WARNING"):
            malformed = fetch_lichess_profile("badjson")
        self.assertFalse(malformed["ok"])
        self.assertEqual(malformed["error"], "unavailable")

        cache.clear()
        mock_urlopen.return_value = _MockHTTPResponse(b"[1, 2, 3]")
        with self.assertLogs("accounts.lichess", level="WARNING"):
            non_dict = fetch_lichess_profile("listjson")
        self.assertFalse(non_dict["ok"])
        self.assertEqual(non_dict["error"], "unavailable")

    @patch("accounts.lichess.urlopen")
    def test_fetch_lichess_profile_rejects_disabled_and_closed_accounts(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse(_sample_lichess_payload(disabled=True))
        result = fetch_lichess_profile("closedacct")
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "disabled")

        cache.clear()
        mock_urlopen.return_value = _MockHTTPResponse(_sample_lichess_payload(closed=True))
        result_closed = fetch_lichess_profile("closedacct2")
        self.assertFalse(result_closed["ok"])
        self.assertEqual(result_closed["error"], "disabled")


@override_settings(ALLOWED_HOSTS=["localhost", "testserver"])
class LichessProfileViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.alice = User.objects.create_user(
            username="alice",
            password="pw",
            first_name="Alice",
            last_name="Rao",
        )
        self.bob = User.objects.create_user(
            username="bob",
            password="pw",
            first_name="Bob",
            last_name="Verma",
        )
        self.staff = User.objects.create_user(
            username="staffuser",
            password="pw",
            is_staff=True,
        )

    def test_update_lichess_requires_login(self):
        response = self.client.post(reverse("update_lichess_profile"), {"lichess": "DrNykterstein"})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    @patch("accounts.views.fetch_lichess_profile")
    def test_owner_can_link_update_and_unlink_lichess(self, mock_fetch):
        mock_fetch.return_value = normalize_lichess_payload(_sample_lichess_payload(), "DrNykterstein")
        self.client.force_login(self.alice)

        response = self.client.post(
            reverse("update_lichess_profile"),
            {"lichess": "https://lichess.org/@/drnykterstein"},
            follow=True,
        )
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.lichess, "DrNykterstein")
        self.assertContains(response, "Self-reported Lichess handle")
        self.assertContains(response, "3200")
        self.assertContains(response, '2800<span title="Provisional rating">?</span>')
        self.assertContains(response, "GM")
        self.assertContains(response, "Patron")
        self.assertContains(response, "21h 0m")
        self.assertContains(response, "Hyderabad")
        # Ensure Lichess bio is safely HTML-escaped
        self.assertNotContains(response, "<script>alert(1)</script>", html=False)
        self.assertContains(response, "&lt;script&gt;alert(1)&lt;/script&gt;", html=False)

        # Ensure rating history uses json_script cleanly rather than inline JS injection
        html = response.content.decode("utf-8")
        match = re.search(
            r'<script id="rating-history-data" type="application/json">(.*?)</script>',
            html,
            re.S,
        )
        self.assertIsNotNone(match)
        parsed_history = json.loads(match.group(1))
        self.assertIsInstance(parsed_history, list)
        self.assertGreater(len(parsed_history), 0)

        # Updating via blank input unlinks and clears old cache
        with patch("accounts.views.invalidate_lichess_cache") as mock_invalidate:
            self.client.post(reverse("update_lichess_profile"), {"lichess": "   "})
        self.alice.profile.refresh_from_db()
        self.assertIsNone(self.alice.profile.lichess)
        mock_invalidate.assert_called_once_with("DrNykterstein")

    @patch("accounts.views.fetch_lichess_profile")
    def test_update_lichess_json_payload_and_cache_invalidation(self, mock_fetch):
        self.alice.profile.lichess = "OldHandle"
        self.alice.profile.save(update_fields=["lichess"])
        self.client.force_login(self.alice)

        # Malformed JSON
        bad_json = self.client.post(
            reverse("update_lichess_profile"),
            data="{broken",
            content_type="application/json",
        )
        self.assertEqual(bad_json.status_code, 400)

        # Non-string lichess field
        bad_type = self.client.post(
            reverse("update_lichess_profile"),
            data=json.dumps({"lichess": 12345}),
            content_type="application/json",
        )
        self.assertEqual(bad_type.status_code, 400)
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.lichess, "OldHandle")

        # Valid JSON update invalidates old handle cache
        mock_fetch.return_value = normalize_lichess_payload(_sample_lichess_payload(), "DrNykterstein")
        with patch("accounts.views.invalidate_lichess_cache") as mock_invalidate:
            ok_resp = self.client.post(
                reverse("update_lichess_profile"),
                data=json.dumps({"lichess": "drnykterstein"}),
                content_type="application/json",
                HTTP_ACCEPT="application/json",
            )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.json()["lichess_username"], "DrNykterstein")
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.lichess, "DrNykterstein")
        mock_invalidate.assert_called_once_with("OldHandle")

        # JSON unlink
        unlink_resp = self.client.post(
            reverse("update_lichess_profile"),
            data=json.dumps({"action": "unlink"}),
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(unlink_resp.status_code, 200)
        self.assertFalse(unlink_resp.json()["linked"])
        self.assertFalse(unlink_resp.json()["ownership_verified"])
        self.alice.profile.refresh_from_db()
        self.assertIsNone(self.alice.profile.lichess)

    @patch("accounts.views.fetch_lichess_profile")
    def test_invalid_missing_or_disabled_lichess_preserves_existing_link(self, mock_fetch):
        self.alice.profile.lichess = "ExistingUser"
        self.alice.profile.save(update_fields=["lichess"])
        self.client.force_login(self.alice)

        bad_resp = self.client.post(
            reverse("update_lichess_profile"),
            {"lichess": "https://evil.example/@/alice"},
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(bad_resp.status_code, 400)
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.lichess, "ExistingUser")

        for error_code in ("not_found", "disabled"):
            mock_fetch.return_value = {
                "ok": False,
                "error": error_code,
                "message": "err",
                "username": "OtherUser",
            }
            resp = self.client.post(
                reverse("update_lichess_profile"),
                {"lichess": "OtherUser"},
                HTTP_ACCEPT="application/json",
            )
            self.assertEqual(resp.status_code, 400)
            self.alice.profile.refresh_from_db()
            self.assertEqual(self.alice.profile.lichess, "ExistingUser")

    @patch("accounts.views.fetch_lichess_profile")
    def test_unavailable_lichess_saves_username_with_warning_and_renders_fallback(self, mock_fetch):
        mock_fetch.return_value = {
            "ok": False,
            "error": "unavailable",
            "message": "Unable to reach Lichess right now.",
            "username": "AliceLichess",
        }
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse("update_lichess_profile"),
            {"lichess": "@AliceLichess"},
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload["ok"])
        self.assertIn("self-reported", payload["warning"])
        self.assertFalse(payload["ownership_verified"])
        self.alice.profile.refresh_from_db()
        self.assertEqual(self.alice.profile.lichess, "AliceLichess")

        page = self.client.get(reverse("user_profile", args=[self.alice.username]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Unable to reach Lichess right now.")
        self.assertContains(page, "https://lichess.org/@/AliceLichess")

    @patch("accounts.lichess.urlopen")
    def test_public_stats_do_not_verify_ownership_or_require_a_second_lookup(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse(_sample_lichess_payload())
        self.client.force_login(self.alice)
        for handle in ("drnykterstein", "@DrNykterstein"):
            response = self.client.post(
                reverse("update_lichess_profile"),
                {"lichess": handle},
                HTTP_ACCEPT="application/json",
            )
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()["ownership_verified"])
            self.assertTrue(response.json()["data"]["ok"])
        self.client.logout()
        page = self.client.get(reverse("user_profile", args=[self.alice.username]))
        self.assertContains(page, "Self-reported Lichess handle")
        self.assertNotContains(page, 'id="lichess-manage-panel"')
        public = self.client.get(reverse("api_user_lichess", args=[self.alice.username]))
        self.assertFalse(public.json()["ownership_verified"])
        self.assertEqual(mock_urlopen.call_count, 1)

    @patch("accounts.views.fetch_lichess_profile")
    def test_rate_limit_preserves_public_handle_disclosure(self, mock_fetch):
        mock_fetch.return_value = {
            "ok": False, "error": "rate_limited", "message": "Please try again shortly.",
        }
        self.client.force_login(self.alice)
        response = self.client.post(
            reverse("update_lichess_profile"), {"lichess": "AliceChess"}, follow=True,
        )
        self.assertContains(response, "Self-reported Lichess handle")
        self.assertContains(response, "Please try again shortly.")
        self.assertContains(response, "Remove handle")

    def test_unlinked_profile_visibility_for_owner_and_visitor(self):
        self.client.force_login(self.alice)
        own_page = self.client.get(reverse("user_profile", args=[self.alice.username]))
        self.assertEqual(own_page.status_code, 200)
        self.assertContains(own_page, 'id="lichess-link-input"')

        other_page = self.client.get(reverse("user_profile", args=[self.bob.username]))
        self.assertEqual(other_page.status_code, 200)
        self.assertNotContains(other_page, 'id="lichess-section"')

    @patch("accounts.lichess.urlopen")
    def test_api_user_lichess_refresh_permissions_and_cooldown(self, mock_urlopen):
        mock_urlopen.return_value = _MockHTTPResponse(_sample_lichess_payload())

        # Unknown user -> 404
        resp_404 = self.client.get(reverse("api_user_lichess", args=["ghost"]))
        self.assertEqual(resp_404.status_code, 404)

        # Unlinked user
        resp_unlinked = self.client.get(reverse("api_user_lichess", args=[self.alice.username]))
        self.assertEqual(resp_unlinked.status_code, 200)
        self.assertFalse(resp_unlinked.json()["linked"])

        # Linked user - anonymous refresh=1 does NOT force refresh
        self.alice.profile.lichess = "DrNykterstein"
        self.alice.profile.save(update_fields=["lichess"])
        resp_anon = self.client.get(reverse("api_user_lichess", args=[self.alice.username]) + "?refresh=1")
        self.assertEqual(resp_anon.status_code, 200)
        self.assertFalse(resp_anon.json()["refreshed"])

        # Owner refresh=1 forces refresh once, then hits cooldown
        self.client.force_login(self.alice)
        resp_owner_first = self.client.get(reverse("api_user_lichess", args=[self.alice.username]) + "?refresh=1")
        self.assertEqual(resp_owner_first.status_code, 200)
        self.assertTrue(resp_owner_first.json()["refreshed"])
        self.assertTrue(resp_owner_first.json()["data"]["ok"])

        resp_owner_cooldown = self.client.get(reverse("api_user_lichess", args=[self.alice.username]) + "?refresh=1")
        self.assertEqual(resp_owner_cooldown.status_code, 200)
        self.assertFalse(resp_owner_cooldown.json()["refreshed"])

        # Staff refresh=1 is allowed once cooldown clears
        cache.clear()
        self.client.force_login(self.staff)
        resp_staff = self.client.get(reverse("api_user_lichess", args=[self.alice.username]) + "?refresh=1")
        self.assertEqual(resp_staff.status_code, 200)
        self.assertTrue(resp_staff.json()["refreshed"])

    def test_api_profiles_searches_name_username_and_lichess(self):
        self.alice.profile.lichess = "AliceOnLichess"
        self.alice.profile.rating = 1850
        self.alice.profile.save()
        self.bob.profile.rating = 1500
        self.bob.profile.save()

        # Search by Lichess handle
        by_lichess = self.client.get(reverse("api_profiles") + "?search=AliceOnLichess")
        self.assertEqual(by_lichess.status_code, 200)
        profiles = by_lichess.json()["profiles"]
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles[0]["lichess"], "AliceOnLichess")

        # Search by last name
        by_name = self.client.get(reverse("api_profiles") + "?search=Verma")
        self.assertEqual(len(by_name.json()["profiles"]), 1)
        self.assertEqual(by_name.json()["profiles"][0]["username"], "bob")
        
        by_rating = self.client.get(reverse("api_profiles") + "?rating=1800-1999")
        self.assertEqual([p["username"] for p in by_rating.json()["profiles"]], ["alice"])

    def test_leaderboard_displays_linked_lichess_handle(self):
        self.alice.profile.lichess = "AliceLichess"
        self.alice.profile.rating = 1900
        self.alice.profile.save()

        response = self.client.get(reverse("leaderboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "https://lichess.org/@/AliceLichess")
        self.assertContains(response, "@AliceLichess")

    def test_admin_add_user_does_not_duplicate_userprofile(self):
        superuser = User.objects.create_superuser(
            username="admin_test",
            email="admin@example.com",
            password="pw",
        )
        self.client.force_login(superuser)

        response = self.client.post(
            reverse("admin:accounts_user_add"),
            {
                "username": "created_in_admin",
                "password1": "ComplexPass123!",
                "password2": "ComplexPass123!",
            },
        )
        self.assertEqual(response.status_code, 302)
        created = User.objects.get(username="created_in_admin")
        self.assertIsNotNone(created.profile)
