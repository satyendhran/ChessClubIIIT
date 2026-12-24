import json

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Q
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .lichess import (
    can_manual_refresh,
    fetch_lichess_profile,
    invalidate_lichess_cache,
    normalize_lichess_username,
)
from .models import User, UserProfile
from tournaments.models import TournamentResult, TournamentMatch


def _wants_json(request):
    accept = request.headers.get("Accept", "")
    return (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in accept
    )

def user_profile(request, username):
    user = User.objects.filter(username=username).first()
    if not user:
        return redirect("/")

    results = (
        TournamentResult.objects
        .filter(player=user)
        .select_related("tournament")
        .order_by("-tournament__start_date")
    )

    tournaments = []
    for r in results:
        tournaments.append({
            "name": r.tournament.name,
            "date": r.tournament.start_date,
            "result": r.result_text(),
            "result_class": r.badge_class(),
        })
        
    matches_obj = user.matches
    matches = []
    for m in matches_obj:
        opponent = m.player2 if m.player1 == user else m.player1
        
        if m.result == 'DRAW':
            result_class = "badge-warning"
            result_label = "Draw"
        elif (m.result == 'PLAYER1' and m.player1 == user) or (m.result == 'PLAYER2' and m.player2 == user):
            result_class = "badge-success"
            result_label = "Win"
        elif m.result != 'PENDING':
            result_class = "badge-danger"
            result_label = "Loss"
        else:
            result_class = "badge-secondary"
            result_label = "Pending"
        matches.append({
            "result_class": result_class,
            "result": result_label,
            "opponent": opponent,
            "date": m.scheduled_at,
            "fen": getattr(m, "fen", None),
        })
    profile = getattr(user, "profile", None)
    
    rating_history = []
    if profile:
        if profile.rating_history and len(profile.rating_history) > 0:
            rating_history = profile.rating_history
        else:
            import datetime
            import random
            today = datetime.date.today()
            dummy = []
            curr = max(400, profile.rating - random.randint(100, 250))
            for i in range(20, 0, -2):
                d = today - datetime.timedelta(days=i)
                dummy.append({'date': str(d), 'rating': curr})
                curr += random.randint(-15, 40)
            dummy.append({'date': str(today), 'rating': profile.rating})
            rating_history = dummy

    is_own_profile = request.user.is_authenticated and request.user.pk == user.pk
    can_refresh_lichess = request.user.is_authenticated and (
        is_own_profile or request.user.is_staff
    )
    lichess_data = None
    if profile and profile.lichess:
        lichess_data = fetch_lichess_profile(profile.lichess)

    return render(request, 'profile_view.html', context={
        "user": user,
        "profile": profile,
        "tournaments": tournaments,
        "matches": matches,
        "rating_history": rating_history,
        "lichess_data": lichess_data,
        "is_own_profile": is_own_profile,
        "can_refresh_lichess": can_refresh_lichess,
    })


@login_required(login_url='login')
@require_POST
def update_lichess_profile(request):
    profile_obj, _ = UserProfile.objects.get_or_create(user=request.user)
    redirect_url = reverse('user_profile', args=[request.user.username])

    if request.content_type == "application/json":
        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({"ok": False, "error": "Invalid request payload."}, status=400)
        action = str(payload.get("action") or "save").strip().lower()
        raw_username = payload.get("lichess", "")
        if raw_username is not None and not isinstance(raw_username, str):
            return JsonResponse(
                {"ok": False, "error": "Lichess username must be a string."},
                status=400,
            )
    else:
        action = (request.POST.get("action") or "save").strip().lower()
        raw_username = request.POST.get("lichess", "")

    old_username = profile_obj.lichess

    if action == "unlink":
        normalized = None
    else:
        try:
            normalized = normalize_lichess_username(raw_username)
        except ValueError as exc:
            if _wants_json(request):
                return JsonResponse({"ok": False, "error": str(exc)}, status=400)
            messages.error(request, str(exc))
            return redirect(redirect_url)

    if normalized is None:
        profile_obj.lichess = None
        profile_obj.save(update_fields=["lichess"])
        if old_username:
            invalidate_lichess_cache(old_username)
        msg = "Lichess handle removed." if old_username else "No Lichess handle is saved."
        if _wants_json(request):
            return JsonResponse({
                "ok": True,
                "linked": False,
                "ownership_verified": False,
                "lichess_username": None,
                "message": msg,
                "data": None,
            })
        messages.success(request, msg)
        return redirect(redirect_url)

    # Saving a handle uses the public cache. Only manual refresh bypasses it.
    lichess_result = fetch_lichess_profile(normalized)
    if not lichess_result["ok"] and lichess_result["error"] in {"not_found", "disabled"}:
        error_msg = (
            f"No public Lichess account found for '{normalized}'."
            if lichess_result["error"] == "not_found"
            else f"The Lichess account '{normalized}' is closed."
        )
        if _wants_json(request):
            return JsonResponse({"ok": False, "error": error_msg}, status=400)
        messages.error(request, error_msg)
        return redirect(redirect_url)

    canonical_username = (
        lichess_result["username"] if lichess_result["ok"] else normalized
    )
    profile_obj.lichess = canonical_username
    profile_obj.save(update_fields=["lichess"])
    if old_username and old_username.lower() != canonical_username.lower():
        invalidate_lichess_cache(old_username)

    if lichess_result["ok"]:
        msg = f"Saved @{canonical_username} as your self-reported Lichess handle."
        if _wants_json(request):
            return JsonResponse({
                "ok": True,
                "linked": True,
                "ownership_verified": False,
                "lichess_username": canonical_username,
                "message": msg,
                "data": lichess_result,
            })
        messages.success(request, msg)
    else:
        warning_msg = (
            f"Saved @{canonical_username} as your self-reported Lichess handle. "
            + lichess_result["message"]
        )
        if _wants_json(request):
            return JsonResponse({
                "ok": True,
                "linked": True,
                "ownership_verified": False,
                "lichess_username": canonical_username,
                "warning": warning_msg,
                "data": lichess_result,
            })
        messages.warning(request, warning_msg)

    return redirect(redirect_url)


@require_GET
def api_user_lichess(request, username):
    user = User.objects.select_related("profile").filter(username=username).first()
    if not user:
        return JsonResponse({"error": "User not found."}, status=404)

    profile_obj = getattr(user, "profile", None)
    if not profile_obj or not profile_obj.lichess:
        return JsonResponse({
            "username": user.username,
            "linked": False,
            "ownership_verified": False,
            "lichess_username": None,
            "data": None,
        })

    refresh_requested = request.GET.get("refresh", "").lower() in {"1", "true", "yes"}
    can_refresh = request.user.is_authenticated and (
        request.user.pk == user.pk or request.user.is_staff
    )
    force_refresh = (
        refresh_requested
        and can_refresh
        and can_manual_refresh(profile_obj.lichess)
    )

    data = fetch_lichess_profile(profile_obj.lichess, force_refresh=force_refresh)
    return JsonResponse({
        "username": user.username,
        "linked": True,
        "ownership_verified": False,
        "lichess_username": profile_obj.lichess,
        "refreshed": force_refresh,
        "data": data,
    })

def profile(request):
    users = User.objects.all()
    active_count = len(users)
    avg_rating_val = UserProfile.objects.aggregate(avg=Avg('rating'))['avg']
    avg_rating = int(avg_rating_val) if avg_rating_val else 0
    match_count = len(TournamentMatch.objects.all())
    curr_user = None
    if request.user.is_authenticated:
        curr_user = request.user
    return render(request, 'profile.html',
                  {
                      "active_count": active_count,
                      "avg_rating": avg_rating,
                      "match_count": match_count,
                      "curr_user": curr_user,
                      })

@require_GET
def api_profiles(request):
    search = request.GET.get('search', '')
    rating = request.GET.get('rating', '')

    users = User.objects.select_related('profile').all()

    if search:
        users = users.filter(
            Q(username__icontains=search)
            | Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(profile__lichess__icontains=search)
        )

    if rating:
        if rating == '2000+':
            users = users.filter(profile__rating__gte=2000)
        elif rating == '1800-1999':
            users = users.filter(profile__rating__gte=1800, profile__rating__lte=1999)
        elif rating == '1600-1799':
            users = users.filter(profile__rating__gte=1600, profile__rating__lte=1799)
        elif rating == '1400-1599':
            users = users.filter(profile__rating__gte=1400, profile__rating__lte=1599)
        elif rating == '<1400':
            users = users.filter(profile__rating__lt=1400)

    data = []
    for index, user in enumerate(users, start=1):
        data.append({
            "username": user.username,
            "name": user.display_name,
            "rating": user.profile.rating,
            "rank": index,  # dynamic rank
            "profile_url": f"/profile/{user.username}/",
            "lichess": user.profile.lichess,
        })
    return JsonResponse({"profiles": data})
