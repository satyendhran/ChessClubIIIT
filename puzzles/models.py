from django.conf import settings
from django.db import models


class Puzzle(models.Model):
    DAILY = "daily"
    CUSTOM = "custom"
    SOURCES = [(DAILY, "Lichess daily"), (CUSTOM, "Club custom")]

    source = models.CharField(max_length=10, choices=SOURCES)
    external_id = models.CharField(max_length=20)
    version = models.PositiveIntegerField(default=1)
    fen = models.CharField(max_length=100)
    solution = models.JSONField()
    rating = models.PositiveIntegerField(null=True, blank=True)
    themes = models.JSONField(default=list, blank=True)
    daily_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "external_id"], name="unique_puzzle_per_source"),
        ]

    def __str__(self):
        return f"{self.get_source_display()} {self.external_id}"


class PuzzleAttempt(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="puzzle_attempts")
    puzzle = models.ForeignKey(Puzzle, on_delete=models.CASCADE, related_name="attempts")
    puzzle_version = models.PositiveIntegerField()
    progress = models.PositiveIntegerField(default=0)
    made_mistake = models.BooleanField(default=False)
    used_hint = models.BooleanField(default=False)
    revealed_solution = models.BooleanField(default=False)
    solved = models.BooleanField(default=False)
    points = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "puzzle"], name="one_attempt_per_member_per_puzzle"),
        ]

    def __str__(self):
        return f"{self.user} on {self.puzzle}"

    @property
    def is_finished(self):
        return self.solved or self.revealed_solution
