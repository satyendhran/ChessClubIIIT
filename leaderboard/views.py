from django.shortcuts import render

from accounts.models import UserProfile
from accounts.rankings import CLUB_RANKING_ORDER, iter_ranked_profiles


def leaderboard(request):
    profiles = (
        UserProfile.objects
        .select_related("user")
        .order_by(*CLUB_RANKING_ORDER)
    )
    leaderboard_data = []
    for profile, current_rank in iter_ranked_profiles(profiles):
        baseline_rank = profile.last_rank if profile.last_rank > 0 else current_rank
        rank_change = baseline_rank - current_rank

        leaderboard_data.append({
            "user": profile.user,
            "current_rank": current_rank,
            "rank_change": rank_change,
            "moved_up": rank_change > 0,
            "moved_down": rank_change < 0,
            "rating_change": profile.rating - profile.last_rating,
        })
    return render(request, 'leaderboard.html', {"leaderboard": leaderboard_data})

    