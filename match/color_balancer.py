"""Balanced White/Black color assignment for club challenges.

Tracks games played as White vs Black, wins in each color, and the most
recent color played. Uses dedicated edge-case handling for a player's
first 2–3 games so small sample sizes never skew win-rate logic.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from django.db.models import Q

from .models import Match

MIN_GAMES_FOR_WIN_RATE = 3


@dataclass(frozen=True)
class ColorStats:
    total_games: int
    white_games: int
    black_games: int
    white_wins: int
    black_wins: int
    last_color: str | None

    @property
    def color_balance(self) -> int:
        """Positive means more games played as White; negative means more as Black."""
        return self.white_games - self.black_games

    @property
    def white_win_rate(self) -> float | None:
        if self.white_games == 0:
            return None
        return self.white_wins / self.white_games

    @property
    def black_win_rate(self) -> float | None:
        if self.black_games == 0:
            return None
        return self.black_wins / self.black_games

    @property
    def win_rate_bias(self) -> float:
        """Positive means stronger with White than Black; 0.0 when insufficient data."""
        if (
            self.total_games < MIN_GAMES_FOR_WIN_RATE
            or self.white_win_rate is None
            or self.black_win_rate is None
        ):
            return 0.0
        return self.white_win_rate - self.black_win_rate


def get_player_color_stats(user) -> ColorStats:
    """Compute White/Black game counts, win counts, and last color from Match history."""
    rows = list(
        Match.objects.filter(
            Q(player_white=user) | Q(player_black=user),
            status__in=["LIVE", "END"],
        )
        .order_by("-start_time", "-id")
        .values_list("player_white_id", "player_black_id", "result")
    )

    white_games = 0
    black_games = 0
    white_wins = 0
    black_wins = 0
    last_color: str | None = None
    user_id = user.id

    for idx, (white_id, black_id, result) in enumerate(rows):
        if white_id == user_id:
            color = "white"
            white_games += 1
            if result == "1-0":
                white_wins += 1
        else:
            color = "black"
            black_games += 1
            if result == "0-1":
                black_wins += 1

        if idx == 0:
            last_color = color

    return ColorStats(
        total_games=white_games + black_games,
        white_games=white_games,
        black_games=black_games,
        white_wins=white_wins,
        black_wins=black_wins,
        last_color=last_color,
    )


def _streak_white_preference(stats: ColorStats) -> float:
    if stats.last_color == "black":
        return 1.0
    if stats.last_color == "white":
        return -1.0
    return 0.0


def assign_colors_with_reason(player_a, player_b, rng: random.Random | None = None) -> dict:
    """Assign (white, black) fairly between player_a and player_b with an explanation."""
    rand = rng or random
    stats_a = get_player_color_stats(player_a)
    stats_b = get_player_color_stats(player_b)

    def _pick(white_user, black_user, reason: str) -> dict:
        return {
            "white": white_user,
            "black": black_user,
            "reason": reason,
            "player_a_stats": stats_a,
            "player_b_stats": stats_b,
        }

    # Edge case 1: Both players have zero games — fair random coin flip.
    if stats_a.total_games == 0 and stats_b.total_games == 0:
        if rand.random() < 0.5:
            return _pick(player_a, player_b, "new_players_random")
        return _pick(player_b, player_a, "new_players_random")

    # Edge case 2: Exactly one player is brand new — honor the returning player's need.
    if stats_a.total_games == 0 or stats_b.total_games == 0:
        if stats_a.total_games == 0:
            newcomer, veteran, vet_stats = player_a, player_b, stats_b
        else:
            newcomer, veteran, vet_stats = player_b, player_a, stats_a

        if vet_stats.color_balance < 0:
            return _pick(veteran, newcomer, "veteran_color_balance")
        if vet_stats.color_balance > 0:
            return _pick(newcomer, veteran, "veteran_color_balance")
        if vet_stats.last_color == "black":
            return _pick(veteran, newcomer, "veteran_alternation")
        if vet_stats.last_color == "white":
            return _pick(newcomer, veteran, "veteran_alternation")
        if rand.random() < 0.5:
            return _pick(player_a, player_b, "newcomer_tie_random")
        return _pick(player_b, player_a, "newcomer_tie_random")

    # Step 1: Primary factor — raw White/Black count balance.
    # Negative color_balance means the player has had more Black than White.
    if stats_a.color_balance != stats_b.color_balance:
        if stats_a.color_balance < stats_b.color_balance:
            return _pick(player_a, player_b, "color_count_balance")
        return _pick(player_b, player_a, "color_count_balance")

    # Step 2: Secondary factor — avoid repeating the last color played.
    # Especially important during a player's first 2–3 games.
    streak_a = _streak_white_preference(stats_a)
    streak_b = _streak_white_preference(stats_b)
    if streak_a != streak_b:
        if streak_a > streak_b:
            return _pick(player_a, player_b, "alternation")
        return _pick(player_b, player_a, "alternation")

    # Edge case 3: Early games (< 3 total for either player) — skip win-rate logic.
    if (
        stats_a.total_games < MIN_GAMES_FOR_WIN_RATE
        or stats_b.total_games < MIN_GAMES_FOR_WIN_RATE
    ):
        if rand.random() < 0.5:
            return _pick(player_a, player_b, "early_games_random")
        return _pick(player_b, player_a, "early_games_random")

    # Step 3: Tertiary factor — win-rate balance across White vs Black.
    # Lower win_rate_bias means the player performs relatively worse with White
    # (or better with Black), so giving them White helps balance both colors.
    bias_diff = stats_b.win_rate_bias - stats_a.win_rate_bias
    if abs(bias_diff) > 0.05:
        if bias_diff > 0:
            return _pick(player_a, player_b, "win_rate_balance")
        return _pick(player_b, player_a, "win_rate_balance")

    # Final tie-breaker: fair random 50/50.
    if rand.random() < 0.5:
        return _pick(player_a, player_b, "tie_random")
    return _pick(player_b, player_a, "tie_random")


def choose_colors(player_a, player_b, rng: random.Random | None = None):
    """Return (white_player, black_player) balanced across history."""
    assignment = assign_colors_with_reason(player_a, player_b, rng=rng)
    return assignment["white"], assignment["black"]
