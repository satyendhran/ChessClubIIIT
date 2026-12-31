from django.contrib import admin

from .models import Puzzle, PuzzleAttempt


@admin.register(Puzzle)
class PuzzleAdmin(admin.ModelAdmin):
    list_display = ("external_id", "source", "version", "rating", "daily_date")
    list_filter = ("source",)
    search_fields = ("external_id",)


@admin.register(PuzzleAttempt)
class PuzzleAttemptAdmin(admin.ModelAdmin):
    list_display = ("user", "puzzle", "solved", "points", "made_mistake", "used_hint", "revealed_solution", "started_at")
    list_filter = ("solved", "puzzle__source")
    search_fields = ("user__username", "puzzle__external_id")
    readonly_fields = [field.name for field in PuzzleAttempt._meta.fields]
