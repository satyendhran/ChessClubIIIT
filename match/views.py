from __future__ import annotations

from datetime import timedelta
import json
import logging

from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.db.models import IntegerField, Q, Value
from django.db.models.functions import Coalesce, Greatest
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from IIITChessClub.lichess import (
    PRESET_TIME_CONTROLS,
    create_open_challenge,
    fetch_game_status,
    get_direct_play_options,
    parse_time_control,
)

from .color_balancer import assign_colors_with_reason, get_player_color_stats
from .models import ChallengeRequest, Match

logger = logging.getLogger(__name__)
User = get_user_model()

LOBBY_LIVE_LIMIT = 40
LOBBY_RECENT_LIMIT = 20
LOBBY_LEADERBOARD_LIMIT = 50
LOBBY_SYNC_LOCK_KEY = "lichess_lobby_sync_lock:v1"
LOBBY_SYNC_COOLDOWN_SECONDS = 15
CHALLENGE_NOTIFY_CACHE_PREFIX = "challenge_match_queue:v1:"
CHALLENGE_NOTIFY_TTL = 3600


def _display_name(user):
    return user.display_name if user else None


def _player_rating(user):
    profile = getattr(user, "profile", None)
    return profile.rating if profile else 600


def _rating_expr(path):
    return Coalesce(path, Value(0), output_field=IntegerField())


def _top_rating_expr():
    return Greatest(
        _rating_expr("player_white__profile__rating"),
        _rating_expr("player_black__profile__rating"),
    )


def _user_has_active_match(user):
    """Kept as a compatibility helper for older modules; multi-match play is enabled."""
    return Match.objects.filter(
        Q(player_white=user) | Q(player_black=user),
        status="LIVE",
    ).exists()


def _notify_key(user_id):
    return f"{CHALLENGE_NOTIFY_CACHE_PREFIX}{user_id}"


def _store_challenge_match(user_id, match_info):
    key = _notify_key(user_id)
    queue = cache.get(key) or []
    if not isinstance(queue, list):
        queue = []
    if not any(item.get("match_id") == match_info.get("match_id") for item in queue):
        queue.append(match_info)
    cache.set(key, queue, CHALLENGE_NOTIFY_TTL)


def _pop_match_notification(user_id):
    key = _notify_key(user_id)
    queue = cache.get(key) or []
    if not isinstance(queue, list) or not queue:
        return None
    item = queue.pop(0)
    if queue:
        cache.set(key, queue, CHALLENGE_NOTIFY_TTL)
    else:
        cache.delete(key)
    return item


def _pop_all_match_notifications(user_id):
    key = _notify_key(user_id)
    queue = cache.get(key) or []
    if not isinstance(queue, list) or not queue:
        return []
    cache.delete(key)
    return queue


def notify_lobby_changed():
    """No-op when WebSockets aren't active; lobby uses lightweight HTTP refresh."""
    return None


def sync_live_lichess_matches(limit=20, force=False):
    """Sync live Lichess match statuses into Match rows with a short cache lock."""
    if not force and cache.get(LOBBY_SYNC_LOCK_KEY):
        return 0
    cache.set(LOBBY_SYNC_LOCK_KEY, True, LOBBY_SYNC_COOLDOWN_SECONDS)

    updated = 0
    live_matches = (
        Match.objects.filter(status="LIVE")
        .exclude(lichess_game_id="")
        .only("id", "lichess_game_id", "status", "result", "end_time")
        .order_by("-start_time")[:limit]
    )
    for match in live_matches:
        status_data = fetch_game_status(match.lichess_game_id)
        if not status_data.get("ok"):
            continue
        if status_data.get("is_finished"):
            match.status = "END"
            match.result = status_data.get("result") or "*"
            match.end_time = timezone.now()
            match.save(update_fields=["status", "result", "end_time"])
            updated += 1
        elif status_data.get("is_aborted"):
            match.status = "END"
            match.result = "*"
            match.end_time = timezone.now()
            match.save(update_fields=["status", "result", "end_time"])
            updated += 1
    return updated


def _serialize_waiting_match(match):
    creator = match.player_white or match.player_black
    open_color = "black" if match.player_black_id is None else "white"
    return {
        "id": match.id,
        "creator_name": _display_name(creator) or "Guest player",
        "creator_rating": _player_rating(creator) if creator else None,
        "time_control": match.time_control or "10+0",
        "open_color": open_color,
        "lichess_game_id": match.lichess_game_id,
        "spectate_url": match.lichess_url,
        "start_time": match.start_time.isoformat() if match.start_time else None,
    }


def _serialize_live_match(match):
    white = match.player_white
    black = match.player_black
    return {
        "id": match.id,
        "white_username": white.username if white else None,
        "black_username": black.username if black else None,
        "white_name": _display_name(white) or "White",
        "black_name": _display_name(black) or "Black",
        "white_rating": _player_rating(white) if white else None,
        "black_rating": _player_rating(black) if black else None,
        "time_control": match.time_control or "10+0",
        "lichess_game_id": match.lichess_game_id,
        "spectate_url": match.lichess_url,
        "start_time": match.start_time.isoformat() if match.start_time else None,
    }


def _serialize_recent_match(match):
    white = match.player_white
    black = match.player_black
    return {
        "id": match.id,
        "white_username": white.username if white else None,
        "black_username": black.username if black else None,
        "white_name": _display_name(white) or "White",
        "black_name": _display_name(black) or "Black",
        "result": match.result,
        "time_control": match.time_control or "10+0",
        "lichess_game_id": match.lichess_game_id,
        "spectate_url": match.lichess_url,
        "end_time": match.end_time.isoformat() if match.end_time else None,
    }


def _serialize_my_active_match(match, user):
    is_white = match.player_white_id == user.id
    opponent = match.player_black if is_white else match.player_white
    play_url = match.white_url if is_white else match.black_url
    return {
        "id": match.id,
        "color": "white" if is_white else "black",
        "opponent_username": opponent.username if opponent else None,
        "opponent_name": _display_name(opponent) or "Opponent",
        "opponent_rating": _player_rating(opponent) if opponent else None,
        "time_control": match.time_control or "10+0",
        "play_url": play_url or match.lichess_url,
        "spectate_url": match.lichess_url,
        "start_time": match.start_time.isoformat() if match.start_time else None,
    }


def _serialize_challenge(challenge, direction="incoming"):
    other = challenge.challenger if direction == "incoming" else challenge.challenged
    return {
        "id": challenge.id,
        "direction": direction,
        "username": other.username,
        "display_name": _display_name(other),
        "rating": _player_rating(other),
        "time_control": challenge.time_control or f"{challenge.base_minutes}+{challenge.increment_seconds}",
        "created_at": challenge.created_at.isoformat(),
    }


def _serialize_leaderboard_players(limit=LOBBY_LEADERBOARD_LIMIT):
    users = (
        User.objects.select_related("profile")
        .order_by("-profile__rating", "username")[:limit]
    )
    players = []
    for idx, u in enumerate(users, start=1):
        players.append({
            "rank": idx,
            "username": u.username,
            "display_name": u.display_name,
            "initials": u.initials,
            "rating": _player_rating(u),
        })
    return players


def lobby_payload(user=None):
    stale_cutoff = timezone.now() - timedelta(minutes=20)
    waiting_qs = (
        Match.objects.filter(status="WAIT", start_time__gte=stale_cutoff)
        .exclude(lichess_game_id="")
        .select_related("player_white", "player_black", "player_white__profile", "player_black__profile")
        .defer("move_history", "pgn", "current_fen")
        .order_by("-start_time")[:20]
    )
    live_qs = (
        Match.objects.filter(status="LIVE")
        .select_related("player_white", "player_black", "player_white__profile", "player_black__profile")
        .defer("move_history", "pgn", "current_fen")
        .annotate(top_rating=_top_rating_expr())
        .order_by("-start_time")[:LOBBY_LIVE_LIMIT]
    )
    recent_qs = (
        Match.objects.filter(status="END")
        .select_related("player_white", "player_black")
        .defer("move_history", "pgn", "current_fen")
        .order_by("-end_time")[:LOBBY_RECENT_LIMIT]
    )
    waiting_count = Match.objects.filter(status="WAIT", start_time__gte=stale_cutoff).exclude(lichess_game_id="").count()
    live_count = Match.objects.filter(status="LIVE").count()
    recent_count = Match.objects.filter(status="END").count()

    payload = {
        "success": True,
        "counts": {
            "waiting": waiting_count,
            "live": live_count,
            "recent": recent_count,
        },
        "limits": {
            "waiting": 20,
            "live": LOBBY_LIVE_LIMIT,
            "recent": LOBBY_RECENT_LIMIT,
        },
        "waiting_matches": [_serialize_waiting_match(m) for m in waiting_qs],
        "live_matches": [_serialize_live_match(m) for m in live_qs],
        "recent_matches": [_serialize_recent_match(m) for m in recent_qs],
        "leaderboard": _serialize_leaderboard_players(),
        "queue": [],
        "queue_size": 0,
    }

    if user and user.is_authenticated:
        incoming = (
            ChallengeRequest.objects.filter(challenged=user, status="PENDING")
            .select_related("challenger", "challenger__profile")
            .order_by("-created_at")
        )
        outgoing = (
            ChallengeRequest.objects.filter(challenger=user, status="PENDING")
            .select_related("challenged", "challenged__profile")
            .order_by("-created_at")
        )
        my_active = (
            Match.objects.filter(
                Q(player_white=user) | Q(player_black=user),
                status="LIVE",
            )
            .select_related("player_white", "player_black", "player_white__profile", "player_black__profile")
            .defer("move_history", "pgn", "current_fen")
            .order_by("-start_time")
        )
        payload["incoming_challenges"] = [_serialize_challenge(c, "incoming") for c in incoming]
        payload["outgoing_challenges"] = [_serialize_challenge(c, "outgoing") for c in outgoing]
        payload["my_active_matches"] = [_serialize_my_active_match(m, user) for m in my_active]
        stats = get_player_color_stats(user)
        payload["my_color_stats"] = {
            "total_games": stats.total_games,
            "white_games": stats.white_games,
            "black_games": stats.black_games,
            "white_wins": stats.white_wins,
            "black_wins": stats.black_wins,
        }
    else:
        payload["incoming_challenges"] = []
        payload["outgoing_challenges"] = []
        payload["my_active_matches"] = []
        payload["my_color_stats"] = None

    return payload


def match_view(request, match_id):
    """Realtime internal board is removed from the website; redirect to Lichess or lobby."""
    match = Match.objects.filter(id=match_id).only("id", "lichess_url").first()
    if match and match.lichess_url:
        return redirect(match.lichess_url)
    return redirect("match_lobby")


def lobby_view(request):
    user = request.user if request.user.is_authenticated else None
    data = lobby_payload(user=user)
    context = {
        "direct_play": get_direct_play_options(),
        "time_controls": PRESET_TIME_CONTROLS,
        "waiting_matches": data["waiting_matches"],
        "live_matches": data["live_matches"],
        "recent_matches": data["recent_matches"],
        "leaderboard": data["leaderboard"],
        "incoming_challenges": data["incoming_challenges"],
        "outgoing_challenges": data["outgoing_challenges"],
        "my_active_matches": data["my_active_matches"],
        "my_color_stats": data["my_color_stats"],
        "counts": data["counts"],
    }
    return render(request, "lobby.html", context)


@require_http_methods(["POST"])
def open_play(request):
    """Create or join an open Lichess challenge for a time control.

    - If an open WAIT match exists for the requested time_control from another player/session,
      assign the opposite color URL (white_url / black_url) and mark the match LIVE.
    - Otherwise call Lichess POST /api/challenge/open, store a WAIT match, and return the
      direct clickable Lichess join URL.
    """
    raw_tc = "10+0"
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
            if isinstance(body, dict) and body.get("time_control"):
                raw_tc = body["time_control"]
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"success": False, "error": "Invalid JSON body."}, status=400)

    try:
        _, increment_seconds, limit_seconds, normalized_tc = parse_time_control(raw_tc)
    except ValueError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    user = request.user if request.user.is_authenticated else None
    session_open_ids = request.session.get("open_play_match_ids") or []
    if not isinstance(session_open_ids, list):
        session_open_ids = []

    stale_cutoff = timezone.now() - timedelta(minutes=20)

    with transaction.atomic():
        waiting_qs = (
            Match.objects.select_for_update()
            .filter(status="WAIT", time_control=normalized_tc, start_time__gte=stale_cutoff)
            .exclude(lichess_game_id="")
            .order_by("start_time", "id")
        )

        # 1. If this same user/session already has an open waiting match for this clock, reuse it.
        if user:
            own_wait = waiting_qs.filter(Q(player_white=user) | Q(player_black=user)).first()
            if own_wait:
                own_color = "white" if own_wait.player_white_id == user.id else "black"
                play_url = own_wait.white_url if own_color == "white" else own_wait.black_url
                return JsonResponse({
                    "success": True,
                    "matched": False,
                    "reused": True,
                    "match_id": own_wait.id,
                    "lichess_game_id": own_wait.lichess_game_id,
                    "play_url": play_url or own_wait.lichess_url,
                    "spectate_url": own_wait.lichess_url,
                    "color": own_color,
                    "time_control": normalized_tc,
                    "message": f"Open {normalized_tc} link ready — waiting for an opponent.",
                })
        elif session_open_ids:
            own_guest = waiting_qs.filter(id__in=session_open_ids).first()
            if own_guest:
                return JsonResponse({
                    "success": True,
                    "matched": False,
                    "reused": True,
                    "match_id": own_guest.id,
                    "lichess_game_id": own_guest.lichess_game_id,
                    "play_url": own_guest.white_url or own_guest.lichess_url,
                    "spectate_url": own_guest.lichess_url,
                    "color": "white",
                    "time_control": normalized_tc,
                    "message": f"Open {normalized_tc} link ready — waiting for an opponent.",
                })

        # 2. Match into an existing open challenge for this exact time format with opposite color.
        candidate = waiting_qs.first()
        if candidate:
            if candidate.player_white_id is not None and candidate.player_black_id is None:
                join_color = "black"
                play_url = candidate.black_url or candidate.lichess_url
                opponent = candidate.player_white
                if user:
                    candidate.player_black = user
            elif candidate.player_black_id is not None and candidate.player_white_id is None:
                join_color = "white"
                play_url = candidate.white_url or candidate.lichess_url
                opponent = candidate.player_black
                if user:
                    candidate.player_white = user
            else:
                # Anonymous creator took white_url; second player gets black_url.
                join_color = "black"
                play_url = candidate.black_url or candidate.lichess_url
                opponent = candidate.player_white
                if user:
                    candidate.player_black = user

            candidate.status = "LIVE"
            candidate.start_time = timezone.now()
            candidate.save(update_fields=["player_white", "player_black", "status", "start_time"])

            return JsonResponse({
                "success": True,
                "matched": True,
                "match_id": candidate.id,
                "lichess_game_id": candidate.lichess_game_id,
                "play_url": play_url,
                "spectate_url": candidate.lichess_url,
                "color": join_color,
                "opponent": _display_name(opponent) or "Club player",
                "time_control": normalized_tc,
                "message": f"Matched into {normalized_tc} game as {join_color}!",
            })

    # 3. No open challenge exists for this time format -> create one on Lichess.
    creator_color = "white"
    if user:
        stats = get_player_color_stats(user)
        if stats.color_balance > 0 or (stats.color_balance == 0 and stats.last_color == "white"):
            creator_color = "black"

    lichess_res = create_open_challenge(
        limit_seconds=limit_seconds,
        increment_seconds=increment_seconds,
        rated=False,
        name=f"IIITH Open {normalized_tc}",
    )
    if not lichess_res.get("ok"):
        return JsonResponse(
            {
                "success": False,
                "error": lichess_res.get("message") or "Could not create Lichess open challenge right now.",
            },
            status=502,
        )

    match = Match.objects.create(
        player_white=user if (user and creator_color == "white") else None,
        player_black=user if (user and creator_color == "black") else None,
        status="WAIT",
        start_time=timezone.now(),
        is_rated=False,
        white_time_ms=limit_seconds * 1000,
        black_time_ms=limit_seconds * 1000,
        increment_ms=increment_seconds * 1000,
        time_control=normalized_tc,
        lichess_game_id=lichess_res["lichess_game_id"],
        lichess_url=lichess_res["spectate_url"],
        white_url=lichess_res["white_url"],
        black_url=lichess_res["black_url"],
    )

    if not user:
        session_open_ids.append(match.id)
        request.session["open_play_match_ids"] = session_open_ids[-10:]

    play_url = lichess_res["white_url"] if creator_color == "white" else lichess_res["black_url"]
    return JsonResponse({
        "success": True,
        "matched": False,
        "match_id": match.id,
        "lichess_game_id": match.lichess_game_id,
        "play_url": play_url,
        "spectate_url": match.lichess_url,
        "color": creator_color,
        "time_control": normalized_tc,
        "message": f"Open {normalized_tc} challenge created ({creator_color}). Share or click to join!",
    })


@require_http_methods(["GET"])
def lobby_data(request):
    try:
        if request.GET.get("sync") in ("1", "true", "yes"):
            sync_live_lichess_matches()
        user = request.user if request.user.is_authenticated else None
        return JsonResponse(lobby_payload(user=user))
    except Exception as exc:
        logger.exception("Failed to load lobby data: %s", exc)
        return JsonResponse({"success": False, "error": "Unable to load lobby data."}, status=500)


def _disabled_realtime_response():
    return JsonResponse(
        {
            "success": False,
            "error": "Internal realtime matches are disabled. Use Lichess challenges from the lobby.",
        },
        status=410,
    )


@login_required
@require_http_methods(["POST"])
def create_match(request):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def join_match(request, match_id):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def create_rematch(request, match_id):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def leave_match(request, match_id):
    return _disabled_realtime_response()


@require_http_methods(["GET"])
def match_state(request, match_id):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def queue_join(request):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def queue_leave(request):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["GET"])
def queue_status(request):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["GET"])
def match_pgn(request, match_id):
    return _disabled_realtime_response()


@login_required
@require_http_methods(["POST"])
def send_challenge(request, username):
    challenged = get_object_or_404(User, username=username)
    if challenged == request.user:
        return JsonResponse({"success": False, "error": "You cannot challenge yourself."}, status=400)

    raw_tc = "10+0"
    if request.body:
        try:
            body = json.loads(request.body.decode("utf-8"))
            if isinstance(body, dict) and body.get("time_control"):
                raw_tc = body["time_control"]
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"success": False, "error": "Invalid JSON body."}, status=400)

    try:
        base_minutes, increment_seconds, _, normalized_tc = parse_time_control(raw_tc)
    except ValueError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=400)

    existing = ChallengeRequest.objects.filter(
        challenger=request.user,
        challenged=challenged,
        time_control=normalized_tc,
        status="PENDING",
    ).first()
    if existing:
        return JsonResponse({
            "success": True,
            "message": f"Challenge ({normalized_tc}) already pending with {challenged.display_name}.",
            "challenge": _serialize_challenge(existing, "outgoing"),
            "challenge_id": existing.id,
        })

    challenge = ChallengeRequest.objects.create(
        challenger=request.user,
        challenged=challenged,
        base_minutes=base_minutes,
        increment_seconds=increment_seconds,
        time_control=normalized_tc,
        is_rated=False,
    )

    return JsonResponse({
        "success": True,
        "message": f"Challenge sent to {challenged.display_name} ({normalized_tc}).",
        "challenge_id": challenge.id,
        "challenge": _serialize_challenge(challenge, "outgoing"),
    })


@login_required
@require_http_methods(["POST"])
def accept_challenge(request, challenge_id):
    challenge = get_object_or_404(
        ChallengeRequest.objects.select_related("challenger", "challenged"),
        id=challenge_id,
        challenged=request.user,
        status="PENDING",
    )

    raw_tc = challenge.time_control or f"{challenge.base_minutes}+{challenge.increment_seconds}"
    try:
        base_minutes, increment_seconds, limit_seconds, normalized_tc = parse_time_control(raw_tc)
    except ValueError:
        base_minutes, increment_seconds, limit_seconds, normalized_tc = 10, 0, 600, "10+0"

    assignment = assign_colors_with_reason(challenge.challenger, challenge.challenged)
    white_user = assignment["white"]
    black_user = assignment["black"]

    lichess_res = create_open_challenge(
        limit_seconds=limit_seconds,
        increment_seconds=increment_seconds,
        rated=False,
        name=f"IIITH: {white_user.username} vs {black_user.username}",
    )
    if not lichess_res.get("ok"):
        return JsonResponse(
            {
                "success": False,
                "error": lichess_res.get("message") or "Could not create Lichess game right now. Please try again.",
            },
            status=502,
        )

    with transaction.atomic():
        locked = get_object_or_404(
            ChallengeRequest.objects.select_for_update(),
            id=challenge_id,
            challenged=request.user,
        )
        if locked.status != "PENDING":
            return JsonResponse({"success": False, "error": "This challenge is no longer pending."}, status=400)

        match = Match.objects.create(
            player_white=white_user,
            player_black=black_user,
            status="LIVE",
            start_time=timezone.now(),
            is_rated=False,
            white_time_ms=limit_seconds * 1000,
            black_time_ms=limit_seconds * 1000,
            increment_ms=increment_seconds * 1000,
            time_control=normalized_tc,
            lichess_game_id=lichess_res["lichess_game_id"],
            lichess_url=lichess_res["spectate_url"],
            white_url=lichess_res["white_url"],
            black_url=lichess_res["black_url"],
        )
        locked.status = "ACCEPTED"
        locked.match = match
        locked.save(update_fields=["status", "match"])

    accepter_is_white = request.user.id == white_user.id
    accepter_url = lichess_res["white_url"] if accepter_is_white else lichess_res["black_url"]
    challenger_url = lichess_res["black_url"] if accepter_is_white else lichess_res["white_url"]

    _store_challenge_match(
        challenge.challenger.id,
        {
            "match_id": match.id,
            "lichess_game_id": match.lichess_game_id,
            "redirect_url": challenger_url,
            "spectate_url": match.lichess_url,
            "color": "black" if accepter_is_white else "white",
            "time_control": normalized_tc,
            "opponent": request.user.display_name,
            "opponent_rating": _player_rating(request.user),
        },
    )

    return JsonResponse({
        "success": True,
        "match_id": match.id,
        "lichess_game_id": match.lichess_game_id,
        "redirect_url": accepter_url,
        "spectate_url": match.lichess_url,
        "color": "white" if accepter_is_white else "black",
        "color_reason": assignment["reason"],
        "time_control": normalized_tc,
        "opponent": challenge.challenger.display_name,
        "opponent_rating": _player_rating(challenge.challenger),
    })


@login_required
@require_http_methods(["POST"])
def decline_challenge(request, challenge_id):
    challenge = get_object_or_404(
        ChallengeRequest,
        id=challenge_id,
        challenged=request.user,
        status="PENDING",
    )
    challenge.status = "DECLINED"
    challenge.save(update_fields=["status"])
    return JsonResponse({"success": True, "message": "Challenge declined."})


@login_required
@require_http_methods(["POST"])
def cancel_challenge(request, challenge_id):
    challenge = get_object_or_404(
        ChallengeRequest,
        id=challenge_id,
        challenger=request.user,
        status="PENDING",
    )
    challenge.status = "CANCELLED"
    challenge.save(update_fields=["status"])
    return JsonResponse({"success": True, "message": "Challenge cancelled."})


@login_required
@require_http_methods(["GET"])
def challenge_status(request):
    """Poll for accepted Lichess challenges (supports multiple concurrent matches)."""
    notifications = _pop_all_match_notifications(request.user.id)
    if notifications:
        first = notifications[0]
        return JsonResponse({
            "matched": True,
            "matches": notifications,
            "match_id": first["match_id"],
            "redirect_url": first["redirect_url"],
            "spectate_url": first.get("spectate_url"),
            "opponent": first.get("opponent", ""),
            "opponent_rating": first.get("opponent_rating"),
            "color": first.get("color", ""),
            "time_control": first.get("time_control", ""),
        })

    incoming = ChallengeRequest.objects.filter(challenged=request.user, status="PENDING").count()
    outgoing = ChallengeRequest.objects.filter(challenger=request.user, status="PENDING").count()
    return JsonResponse({
        "matched": False,
        "matches": [],
        "incoming_count": incoming,
        "outgoing_count": outgoing,
    })


@login_required
@require_http_methods(["GET"])
def list_challenges(request):
    incoming = (
        ChallengeRequest.objects.filter(challenged=request.user, status="PENDING")
        .select_related("challenger", "challenger__profile")
        .order_by("-created_at")
    )
    outgoing = (
        ChallengeRequest.objects.filter(challenger=request.user, status="PENDING")
        .select_related("challenged", "challenged__profile")
        .order_by("-created_at")
    )
    return JsonResponse({
        "success": True,
        "incoming": [_serialize_challenge(c, "incoming") for c in incoming],
        "outgoing": [_serialize_challenge(c, "outgoing") for c in outgoing],
    })
