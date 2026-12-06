"""Choix de l'hôpital pour les commandes (--hopital CODE)."""
from django.core.management.base import CommandError

from clinique.models import Hopital


def ajouter_option(parser):
    parser.add_argument("--hopital", help="code de l'hôpital (facultatif s'il n'y en a qu'un)")


def choisir_hopital(code):
    if code:
        hopital = Hopital.objects.filter(code=code).first()
        if hopital is None:
            raise CommandError(f"Hôpital « {code} » introuvable. Codes existants : {codes()}")
        return hopital
    hopitaux = list(Hopital.objects.all()[:2])
    if len(hopitaux) == 1:
        return hopitaux[0]
    if not hopitaux:
        raise CommandError("Aucun hôpital : créez-en un avec « python manage.py creer_hopital ».")
    raise CommandError(f"Plusieurs hôpitaux : précisez --hopital CODE ({codes()}).")


def codes():
    return ", ".join(Hopital.objects.values_list("code", flat=True)) or "aucun"
