import json
import logging
import re
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from django.core.cache import cache

from IIITChessClub.lichess_limits import back_off, begin_request, end_request

logger = logging.getLogger(__name__)

LICHESS_API_BASE = "https://lichess.org/api/user/"
LICHESS_PROFILE_BASE = "https://lichess.org/@/"
LICHESS_USER_AGENT = "ChessClubIIIT/1.0 (https://lichess.org)"

LICHESS_CACHE_TTL=900
LICHESS_NOT_FOUND_TTL = 120
LICHESS_ERROR_TTL =60
LICHESS_REFRESH_COOLDOWN=30
LICHESS_REQUEST_TIMEOUT=4
LICHESS_MAX_RESPONSE_BYTES=256*1024  


_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,28}[A-Za-z0-9]$")
_ALLOWED_HOSTS = {"lichess.org", "www.lichess.org"}


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)

_PERF_FIELDS = (("bullet", "Bullet"),
    ("blitz", "Blitz"),("rapid", "Rapid"), ("classical", "Classical"), ("correspondence", "Correspondence"), ("puzzle", "Puzzles"),)


def _cache_key(username):
    return f"lichess_profile:v1:{username.lower()}"

def _refresh_cooldown_key(username):
    return f"lichess_refresh_cd:v1:{username.lower()}"


def build_lichess_profile_url(username):
    return f"{LICHESS_PROFILE_BASE}{quote(username, safe='')}"


def normalize_lichess_username(raw_value):
    """Validate and normalize an optional Lichess username or profile URL.
    Returns ``None`` when blank, or the cleaned username string otherwise.
    Raises ``ValueError`` with a user-facing message when invalid.
    """
    if raw_value is None:
        return None

    value = str(raw_value).strip()
    if not value:
        return None

    if "://" in value or value.lower().startswith(("lichess.org/", "www.lichess.org/")):
        candidate_url = value if "://" in value else f"https://{value}"
        parsed = urlparse(candidate_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in {"http", "https"} or host not in _ALLOWED_HOSTS:
            raise ValueError("Please enter a valid Lichess username or lichess.org/@/username URL.")
        path = parsed.path.strip("/")
        if not path.startswith("@/"):
            raise ValueError("Lichess profile URLs must look like https://lichess.org/@/username.")
        segments = [seg for seg in path[2:].split("/") if seg]
        if len(segments) != 1:
            raise ValueError("Please enter a valid Lichess profile URL without extra path segments.")
        value = segments[0]

    if value.startswith("@"):
        value = value[1:]

    if not _USERNAME_RE.match(value):
        raise ValueError(
            "Lichess username must be 2–30 characters using letters, numbers, underscores, or hyphens."
        )

    return value


def format_play_time(total_seconds):
    if not isinstance(total_seconds, (int, float)) or total_seconds <= 0:
        return None
    total_minutes = int(total_seconds // 60)
    days, rem_minutes = divmod(total_minutes, 60 * 24)
    hours, minutes = divmod(rem_minutes, 60)
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{max(minutes, 1)}m"


def _format_epoch_date(epoch_ms):
    if not isinstance(epoch_ms, (int, float)) or epoch_ms <= 0:
        return None
    try:
        dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)
        return dt.strftime("%b %Y")
    except (OverflowError, OSError, ValueError):
        return None


def _format_epoch_iso(epoch_ms):
    if not isinstance(epoch_ms, (int, float)) or epoch_ms <= 0:
        return None
    try:
        dt = datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)
        return dt.isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def normalize_lichess_payload(data, fallback_username):
    """Extract and sanitize public profile fields from a Lichess API response."""
    if not isinstance(data, dict):
        raise ValueError("Unexpected response format from Lichess.")

    raw_username = data.get("username") or fallback_username
    try:
        canonical_username = normalize_lichess_username(raw_username) or fallback_username
    except ValueError:
        canonical_username = fallback_username

    perfs = data.get("perfs") if isinstance(data.get("perfs"), dict) else {}
    ratings = []
    for key, label in _PERF_FIELDS:
        perf = perfs.get(key)
        if not isinstance(perf, dict):
            continue
        rating = perf.get("rating")
        games = perf.get("games", 0)
        if not _is_int(rating) or not _is_int(games) or games <= 0:
            continue
        prog = perf.get("prog")
        ratings.append({
            "key": key,
            "label": label,
            "rating": rating,
            "games": games,
            "prog": prog if _is_int(prog) else 0,
            "provisional": bool(perf.get("prov", False)),
        })

    count = data.get("count") if isinstance(data.get("count"), dict) else {}
    play_time = data.get("playTime") if isinstance(data.get("playTime"), dict) else {}
    bio_obj = data.get("profile") if isinstance(data.get("profile"), dict) else {}

    bio_text = bio_obj.get("bio")
    if isinstance(bio_text, str):
        bio_text = bio_text.strip()
        if len(bio_text) > 300:
            bio_text = bio_text[:297].rstrip() + "..."
    else:
        bio_text = None

    location = bio_obj.get("location")
    location = location.strip()[:100] if isinstance(location, str) and location.strip() else None

    flag = bio_obj.get("flag") or bio_obj.get("country")
    country = flag.strip()[:10] if isinstance(flag, str) and flag.strip() else None

    fide_rating = bio_obj.get("fideRating")
    fide_rating = fide_rating if _is_int(fide_rating) and fide_rating > 0 else None

    title = data.get("title")
    title = title.strip()[:10] if isinstance(title, str) and title.strip() else None

    return {
        "ok": True,
        "username": canonical_username,
        "id": str(data.get("id") or canonical_username).lower(),
        "title": title,
        "patron": bool(data.get("patron", False)),
        "verified": bool(data.get("verified", False)),
        "disabled": bool(data.get("disabled", False) or data.get("closed", False)),
        "tos_violation": bool(data.get("tosViolation", False)),
        "profile_url": build_lichess_profile_url(canonical_username),
        "ratings": ratings,
        "stats": {
            "total_games": count.get("all", 0) if _is_int(count.get("all")) else 0,
            "rated_games": count.get("rated", 0) if _is_int(count.get("rated")) else 0,
            "wins": count.get("win", 0) if _is_int(count.get("win")) else 0,
            "losses": count.get("loss", 0) if _is_int(count.get("loss")) else 0,
            "draws": count.get("draw", 0) if _is_int(count.get("draw")) else 0,
            "playing": count.get("playing", 0) if _is_int(count.get("playing")) else 0,
            "play_time": format_play_time(play_time.get("total")),
        },
        "bio_info": {
            "bio": bio_text,
            "location": location,
            "country": country,
            "fide_rating": fide_rating,
        },
        "created_at": _format_epoch_date(data.get("createdAt")),
        "seen_at": _format_epoch_iso(data.get("seenAt")),
        "fetched_at": datetime.now(tz=timezone.utc).isoformat(),
    }


def _error_result(username, error_code, message):
    return {
        "ok": False,
        "username": username,
        "error": error_code,
        "message": message,
        "profile_url": build_lichess_profile_url(username) if username else None,
        "fetched_at": datetime.now(tz=timezone.utc).isoformat(),
    }


def invalidate_lichess_cache(username):
    """Remove cached Lichess data for a username."""
    if not username:
        return
    try:
        normalized = normalize_lichess_username(username)
    except ValueError:
        normalized = username.strip()
    if normalized:
        cache.delete(_cache_key(normalized))


def can_manual_refresh(username):
    """Return True if a manual refresh for this username is outside cooldown."""
    if not username:
        return False
    return not cache.get(_refresh_cooldown_key(username))


def fetch_lichess_profile(raw_username, *, force_refresh=False, timeout=LICHESS_REQUEST_TIMEOUT):
    """Fetch public Lichess profile data with caching and graceful error handling."""
    try:
        username = normalize_lichess_username(raw_username)
    except ValueError as exc:
        return _error_result(None, "invalid_username", str(exc))

    if not username:
        return None

    key = _cache_key(username)
    if not force_refresh:
        cached = cache.get(key)
        if cached is not None:
            return cached

    url = f"{LICHESS_API_BASE}{quote(username, safe='')}"
    request = Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": LICHESS_USER_AGENT,
        },
    )

    request_token = begin_request()
    if not request_token:
        return _error_result(
            username, "rate_limited", "Lichess requests are busy. Please try again shortly."
        )
    try:
        with urlopen(request, timeout=timeout) as response:
            raw_body = response.read(LICHESS_MAX_RESPONSE_BYTES).decode("utf-8")
        payload = json.loads(raw_body)
        result = normalize_lichess_payload(payload, username)
        if result["disabled"]:
            result = _error_result(
                result["username"],
                "disabled",
                "This Lichess account has been closed.",
            )
            cache.set(key, result, LICHESS_NOT_FOUND_TTL)
        else:
            cache.set(key, result, LICHESS_CACHE_TTL)
            if result["username"].lower() != username.lower():
                cache.set(_cache_key(result["username"]), result, LICHESS_CACHE_TTL)
    except HTTPError as exc:
        if exc.code == 404:
            result = _error_result(username, "not_found", "Lichess user not found.")
            cache.set(key, result, LICHESS_NOT_FOUND_TTL)
        elif exc.code == 429:
            back_off()
            logger.warning("Lichess API rate limit hit for username=%s", username)
            result = _error_result(
                username,
                "rate_limited",
                "Lichess API rate limit reached. Please try again shortly.",
            )
            cache.set(key, result, LICHESS_ERROR_TTL)
        else:
            logger.warning("Lichess API HTTP %s for username=%s", exc.code, username)
            result = _error_result(
                username,
                "unavailable",
                "Unable to load Lichess profile data right now.",
            )
            cache.set(key, result, LICHESS_ERROR_TTL)
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("Lichess API error for username=%s: %s", username, exc)
        result = _error_result(
            username,
            "unavailable",
            "Unable to reach Lichess right now. Please try again later.",
        )
        cache.set(key, result, LICHESS_ERROR_TTL)
    finally:
        end_request(request_token)

    if force_refresh:
        cache.set(_refresh_cooldown_key(username), True, LICHESS_REFRESH_COOLDOWN)

    return result
