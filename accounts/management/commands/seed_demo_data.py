from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from newsletters.models import Newsletter
from tournaments.models import Tournament, TournamentRegistration


class Command(BaseCommand):
    help = "Create synthetic club members, an upcoming tournament and a newsletter for local development."

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Demo data requires DEBUG=True.")

        User = get_user_model()
        players = []
        for name, rating in (("Ada", 1450), ("Blair", 1200), ("Casey", 1050), ("Drew", 850)):
            player, created = User.objects.get_or_create(
                username=f"demo_{name.lower()}",
                defaults={"first_name": name, "last_name": "Demo"},
            )
            if created:
                player.set_unusable_password()
                player.save(update_fields=["password"])
                player.profile.rating = rating
                player.profile.save(update_fields=["rating"])
            players.append(player)

        tournament, _ = Tournament.objects.get_or_create(
            name="Demo Club Rapid",
            defaults={
                "mode": "OFFLINE",
                "pairing_type": "SWISS",
                "status": "UPCOMING",
                "start_date": timezone.localdate() + timedelta(days=7),
                "description": "Synthetic tournament for local development.",
                "base_minutes": 10,
                "increment_seconds": 5,
                "total_rounds": 3,
            },
        )
        for player in players:
            TournamentRegistration.objects.get_or_create(tournament=tournament, user=player)

        Newsletter.objects.get_or_create(
            slug="demo-club-newsletter",
            defaults={
                "title": "Demo Club Newsletter",
                "excerpt": "An example newsletter using synthetic data.",
                "content": "<p>Welcome to the demo chess club.</p>",
                "author": "Demo Editorial Team",
            },
        )
        self.stdout.write(self.style.SUCCESS("Demo club data created."))
