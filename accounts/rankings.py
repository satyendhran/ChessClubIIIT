import threading
from django.db import connection, transaction

# tie-break rule: highest rating first; ties ordered by username, then user_id.
CLUB_RANKING_ORDER = ("-rating", "user__username", "user_id")
_SQLITE_WRITE_LOCK = threading.RLock()


class _nullcontext:
    def __enter__(self):
        return None

    def __exit__(self, *args):
        return False

def sqlite_write_guard():
    """Serialize write transactions on SQLite where row-level FOR UPDATE locks are no-ops."""
    return _SQLITE_WRITE_LOCK if connection.vendor == "sqlite" else _nullcontext()


def iter_ranked_profiles(profiles):
    """Yield ``(profile, rank)`` pairs using competition ranking (1, 1, 3)."""
    prev_rating = None
    current_rank = 0
    for index, profile in enumerate(profiles, start=1):
        if prev_rating is None or profile.rating != prev_rating:
            current_rank = index
            prev_rating = profile.rating
        yield profile, current_rank


def recalculate_club_ranks():
    """Persist club ``rank`` and ``last_rank`` transactionally when ratings change."""
    from .models import UserProfile
    with sqlite_write_guard():
        with transaction.atomic():
            profiles = list(
                UserProfile.objects
                .select_for_update()
                .select_related("user")
                .order_by(*CLUB_RANKING_ORDER)
            )
            to_update = []
            updated_map = {}
            for profile, current_rank in iter_ranked_profiles(profiles):
                if profile.rank != current_rank:
                    profile.last_rank = profile.rank if profile.rank > 0 else current_rank
                    profile.rank = current_rank
                    to_update.append(profile)
                    updated_map[profile.pk] = (profile.rank, profile.last_rank)
            if to_update:
                UserProfile.objects.bulk_update(to_update, ["rank", "last_rank"])
            return updated_map
