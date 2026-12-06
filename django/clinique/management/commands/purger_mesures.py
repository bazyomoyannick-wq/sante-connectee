"""
Supprime des mesures.

    python manage.py purger_mesures --jours 7       # mesures de plus de 7 jours
    python manage.py purger_mesures --simulation    # toutes les mesures simulées (et leurs alertes)
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from clinique.models import Alerte, Mesure


class Command(BaseCommand):
    help = "Supprime les anciennes mesures, ou toutes les mesures simulées."

    def add_arguments(self, parser):
        parser.add_argument("--jours", type=int, default=None)
        parser.add_argument("--simulation", action="store_true",
                            help="supprime toutes les mesures venant du simulateur, et leurs alertes")

    def handle(self, *args, jours, simulation, **opts):
        if simulation:
            a, _ = Alerte.objects.filter(mesure__source="simulation").delete()
            n, _ = Mesure.objects.filter(source="simulation").delete()
            self.stdout.write(self.style.SUCCESS(f"{n} mesures simulées et {a} alertes associées supprimées."))
            return
        jours = 7 if jours is None else jours
        n, _ = Mesure.objects.filter(horodatage__lt=timezone.now() - timedelta(days=jours)).delete()
        self.stdout.write(self.style.SUCCESS(f"{n} mesures supprimées."))
