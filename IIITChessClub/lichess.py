"""Shared Django client for public Lichess API endpoints and play links.

Designed to work with zero linked accounts or OAuth credentials.
Uses Django's configured cache backend and stdlib urllib with timeouts,
response-size limits, and structured error results.
"""

from __future__ import annotations

import json
import logging
import re
import ssl
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

try:
    import certifi
    _SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
except Exception:
    _SSL_CONTEXT = ssl.create_default_context()

from django.core.cache import cache

from .lichess_limits import back_off, begin_request, end_request

logger = logging.getLogger(__name__)

LICHESS_SITE_BASE = "https://lichess.org"
LICHESS_API_BASE = "https://lichess.org/api"
LICHESS_USER_AGENT = "ChessClubIIIT/1.0 (https://lichess.org)"

LICHESS_REQUEST_TIMEOUT = 4
LICHESS_MAX_RESPONSE_BYTES = 256 * 1024

LICHESS_STATUS_CACHE_TTL = 20
LICHESS_FINISHED_CACHE_TTL = 3600
LICHESS_ERROR_TTL = 15

_GAME_ID_RE = re.compile(r"^[A-Za-z0-9]{8,12}$")
_TIME_CONTROL_RE = re.compile(r"^(\d{1,3})\+(\d{1,3})$")

_LIVE_STATUSES = {"created", "started"}
_ABORTED_STATUSES = {"aborted", "noStart", "nostart"}
_DRAW_STATUSES = {"draw", "stalemate"}

PRESET_TIME_CONTROLS = [
    {"value": "1+0", "category": "Bullet", "label": "1 + 0", "limit_seconds": 60, "increment_seconds": 0},
    {"value": "2+1", "category": "Bullet", "label": "2 + 1", "limit_seconds": 120, "increment_seconds": 1},
    {"value": "3+0", "category": "Blitz", "label": "3 + 0", "limit_seconds": 180, "increment_seconds": 0},
    {"value": "3+2", "category": "Blitz", "label": "3 + 2", "limit_seconds": 180, "increment_seconds": 2},
    {"value": "5+0", "category": "Blitz", "label": "5 + 0", "limit_seconds": 300, "increment_seconds": 0},
    {"value": "5+3", "category": "Blitz", "label": "5 + 3", "limit_seconds": 300, "increment_seconds": 3},
    {"value": "10+0", "category": "Rapid", "label": "10 + 0", "limit_seconds": 600, "increment_seconds": 0},
    {"value": "10+5", "category": "Rapid", "label": "10 + 5", "limit_seconds": 600, "increment_seconds": 5},
    {"value": "15+10", "category": "Rapid", "label": "15 + 10", "limit_seconds": 900, "increment_seconds": 10},
    {"value": "30+0", "category": "Classical", "label": "30 + 0", "limit_seconds": 1800, "increment_seconds": 0},
]

PRESET_TIME_CONTROL_VALUES = {tc["value"] for tc in PRESET_TIME_CONTROLS}


def _now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _error_result(error_code: str, message: str, **extra) -> dict:
    payload = {
        "ok": False,
        "error": error_code,
        "message": message,
        "fetched_at": _now_iso(),
    }
    payload.update(extra)
    return payload


def is_valid_game_id(game_id: str | None) -> bool:
    return bool(game_id and _GAME_ID_RE.match(str(game_id).strip()))


def parse_time_control(raw_value: str | None, default: str = "10+0") -> tuple[int, int, int, str]:
    """Validate and parse a time control like '10+0'.

    Returns (base_minutes, increment_seconds, limit_seconds, normalized_str).
    Raises ValueError on invalid input.
    """
    value = str(raw_value if raw_value is not None else default).strip()
    if not value:
        value = default

    match = _TIME_CONTROL_RE.match(value)
    if not match:
        raise ValueError("Time control must be formatted like '5+3' or '10+0'.")

    base_minutes = int(match.group(1))
    increment_seconds = int(match.group(2))
    if base_minutes < 1 or base_minutes > 180:
        raise ValueError("Base time must be between 1 and 180 minutes.")
    if increment_seconds < 0 or increment_seconds > 60:
        raise ValueError("Increment must be between 0 and 60 seconds.")

    normalized = f"{base_minutes}+{increment_seconds}"
    return base_minutes, increment_seconds, base_minutes * 60, normalized


def build_spectate_url(game_id: str) -> str:
    cleaned = str(game_id).strip()
    return f"{LICHESS_SITE_BASE}/{quote(cleaned, safe='')}"


def build_color_url(game_id: str, color: str) -> str:
    cleaned = str(game_id).strip()
    side = "white" if color == "white" else "black"
    return f"{LICHESS_SITE_BASE}/{quote(cleaned, safe='')}?color={side}"


def build_challenge_friend_url(time_control: str = "10+0") -> str:
    base_minutes, increment_seconds, _, _ = parse_time_control(time_control)
    query = urlencode({"time": base_minutes, "increment": increment_seconds})
    return f"{LICHESS_SITE_BASE}/?{query}#friend"


def build_computer_url(time_control: str = "10+0") -> str:
    base_minutes, increment_seconds, _, _ = parse_time_control(time_control)
    query = urlencode({"time": base_minutes, "increment": increment_seconds})
    return f"{LICHESS_SITE_BASE}/?{query}#ai"


def get_direct_play_options() -> dict:
    """Return structured direct Lichess play links with no account linking required."""
    return {
        "time_controls": [
            {
                **tc,
                "friend_url": build_challenge_friend_url(tc["value"]),
                "computer_url": build_computer_url(tc["value"]),
            }
            for tc in PRESET_TIME_CONTROLS
        ],
        "modes": [
            {
                "key": "pairing",
                "title": "Quick Pairing",
                "description": "Open Lichess lobby to join a live pool.",
                "url": f"{LICHESS_SITE_BASE}/",
            },
            {
                "key": "friend",
                "title": "Play a Friend",
                "description": "Generate a private Lichess invite link.",
                "url": build_challenge_friend_url("10+0"),
            },
            {
                "key": "computer",
                "title": "Play Computer",
                "description": "Practice against Stockfish at any level.",
                "url": build_computer_url("10+0"),
            },
            {
                "key": "puzzles",
                "title": "Puzzles",
                "description": "Solve daily and rated tactical puzzles.",
                "url": f"{LICHESS_SITE_BASE}/training",
            },
            {
                "key": "tv",
                "title": "Lichess TV",
                "description": "Watch featured top-rated games live.",
                "url": f"{LICHESS_SITE_BASE}/tv",
            },
            {
                "key": "analysis",
                "title": "Analysis Board",
                "description": "Explore positions and review PGNs.",
                "url": f"{LICHESS_SITE_BASE}/analysis",
            },
        ],
    }


def request_json(
    url: str,
    *,
    method: str = "GET",
    data: dict | None = None,
    headers: dict | None = None,
    timeout: int = LICHESS_REQUEST_TIMEOUT,
    cache_key: str | None = None,
    cache_ttl: int | None = None,
    error_ttl: int = LICHESS_ERROR_TTL,
) -> dict:
    """Perform a bounded JSON HTTP request to Lichess with optional GET caching."""
    method_upper = method.upper()
    if method_upper == "GET" and cache_key:
        cached = cache.get(cache_key)
        if cached is not None:
            return cached

    req_headers = {
        "Accept": "application/json",
        "User-Agent": LICHESS_USER_AGENT,
    }
    if headers:
        req_headers.update(headers)

    encoded_body = None
    if data is not None:
        encoded_body = urlencode(data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    request = Request(url, data=encoded_body, headers=req_headers, method=method_upper)

    token = begin_request()
    if token is None:
        return _error_result(
            "rate_limited",
            "Lichess requests are temporarily paused. Please try again shortly.",
        )

    try:
        with urlopen(request, timeout=timeout, context=_SSL_CONTEXT) as response:
            raw_body = response.read(LICHESS_MAX_RESPONSE_BYTES).decode("utf-8")
        parsed = json.loads(raw_body)
        if not isinstance(parsed, dict):
            raise ValueError("Unexpected non-object JSON response from Lichess.")
        result = {"ok": True, "data": parsed, "fetched_at": _now_iso()}
        if method_upper == "GET" and cache_key and cache_ttl:
            cache.set(cache_key, result, cache_ttl)
        return result
    except HTTPError as exc:
        if exc.code == 404:
            result = _error_result("not_found", "Lichess resource not found.")
        elif exc.code == 429:
            back_off()
            logger.warning("Lichess API rate limit hit for url=%s", url)
            result = _error_result(
                "rate_limited",
                "Lichess API rate limit reached. Please try again shortly.",
            )
        else:
            logger.warning("Lichess API HTTP %s for url=%s", exc.code, url)
            result = _error_result(
                "unavailable",
                "Unable to load data from Lichess right now.",
            )
        if method_upper == "GET" and cache_key and error_ttl:
            cache.set(cache_key, result, error_ttl)
        return result
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        logger.warning("Lichess API error for url=%s: %s", url, exc)
        result = _error_result(
            "unavailable",
            "Unable to reach Lichess right now. Please try again later.",
        )
        if method_upper == "GET" and cache_key and error_ttl:
            cache.set(cache_key, result, error_ttl)
        return result
    finally:
        end_request(token)


def create_open_challenge(
    limit_seconds: int = 600,
    increment_seconds: int = 0,
    *,
    rated: bool = False,
    name: str | None = None,
    timeout: int = LICHESS_REQUEST_TIMEOUT,
) -> dict:
    """Create a public open challenge on Lichess (no OAuth or linked account required).

    Returns canonical URLs constructed from the returned Lichess game/challenge id.
    """
    form_data = {
        "clock.limit": int(limit_seconds),
        "clock.increment": int(increment_seconds),
        "rated": "true" if rated else "false",
    }
    if name:
        form_data["name"] = str(name).strip()[:80]

    response = request_json(
        f"{LICHESS_API_BASE}/challenge/open",
        method="POST",
        data=form_data,
        timeout=timeout,
    )
    if not response["ok"]:
        return response

    challenge = response["data"].get("challenge")
    if not isinstance(challenge, dict):
        challenge = response["data"]
    if not isinstance(challenge, dict):
        return _error_result("invalid_response", "Lichess returned an unexpected challenge format.")

    game_id = str(challenge.get("id") or "").strip()
    if not is_valid_game_id(game_id):
        return _error_result("invalid_response", "Lichess returned an invalid game ID.")

    time_control = challenge.get("timeControl") if isinstance(challenge.get("timeControl"), dict) else {}
    return {
        "ok": True,
        "lichess_game_id": game_id,
        "spectate_url": build_spectate_url(game_id),
        "white_url": build_color_url(game_id, "white"),
        "black_url": build_color_url(game_id, "black"),
        "speed": challenge.get("speed") or "",
        "time_control": time_control.get("show") or f"{limit_seconds // 60}+{increment_seconds}",
        "rated": bool(challenge.get("rated", rated)),
        "fetched_at": response["fetched_at"],
    }


def _game_status_cache_key(game_id: str) -> str:
    return f"lichess_game_status:v1:{game_id}"


def fetch_game_status(
    game_id: str,
    *,
    force_refresh: bool = False,
    timeout: int = LICHESS_REQUEST_TIMEOUT,
) -> dict:
    """Fetch public status/result for a Lichess game ID with adaptive caching."""
    cleaned_id = str(game_id or "").strip()
    if not is_valid_game_id(cleaned_id):
        return _error_result("invalid_game_id", "Invalid Lichess game ID.")

    key = _game_status_cache_key(cleaned_id)
    if not force_refresh:
        cached = cache.get(key)
        if cached is not None:
            return cached

    url = f"{LICHESS_SITE_BASE}/game/export/{quote(cleaned_id, safe='')}?moves=false&pgnInJson=false&opening=false"
    response = request_json(url, method="GET", timeout=timeout)
    if not response["ok"]:
        cache.set(key, response, LICHESS_ERROR_TTL)
        return response

    data = response["data"]
    status = str(data.get("status") or "").strip()
    winner = data.get("winner")
    if winner not in ("white", "black"):
        winner = None

    is_live = status in _LIVE_STATUSES
    is_aborted = status in _ABORTED_STATUSES
    if status in _DRAW_STATUSES:
        result_code = "1/2-1/2"
    elif winner == "white":
        result_code = "1-0"
    elif winner == "black":
        result_code = "0-1"
    else:
        result_code = "*"

    normalized = {
        "ok": True,
        "lichess_game_id": cleaned_id,
        "url": build_spectate_url(cleaned_id),
        "status": status,
        "winner": winner,
        "result": result_code,
        "is_live": is_live,
        "is_aborted": is_aborted,
        "is_finished": not is_live and not is_aborted and bool(status),
        "fetched_at": response["fetched_at"],
    }
    ttl = LICHESS_STATUS_CACHE_TTL if is_live else LICHESS_FINISHED_CACHE_TTL
    cache.set(key, normalized, ttl)
    return normalized
