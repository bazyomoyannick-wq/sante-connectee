"""
Crée (ou réinitialise) un compte du personnel d'un hôpital.

    python manage.py creer_compte_personnel infirmiere --mdp Infirmiere2026                    # utilisateur
    python manage.py creer_compte_personnel chef --mdp Admin2026x --admin                      # administrateur
    python manage.py creer_compte_personnel inf.nord --mdp Nord2026x --hopital chu-nord        # autre hôpital

utilisateur    : consulte, saisit des mesures, acquitte des alertes
administrateur : en plus, supprime des mesures, voit l'historique des suppressions,
                 gère son hôpital dans /admin/ (comptes, patients, cartes, logo)
"""
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from clinique.models import Patient, Profil

from ._hopital import ajouter_option, choisir_hopital


class Command(BaseCommand):
    help = "Crée ou réinitialise un compte du personnel (utilisateur ou administrateur) d'un hôpital."

    def add_arguments(self, parser):
        parser.add_argument("identifiant")
        parser.add_argument("--mdp", required=True)
        parser.add_argument("--admin", action="store_true", help="rôle administrateur")
        ajouter_option(parser)

    def handle(self, *args, identifiant, mdp, admin, hopital, **opts):
        if len(mdp) < 8:
            raise CommandError("Mot de passe trop court (8 caractères minimum).")
        hopital = choisir_hopital(hopital)
        user, cree = User.objects.get_or_create(username=identifiant)
        if Patient.objects.filter(utilisateur=user).exists():
            raise CommandError("Cet identifiant est un compte patient : choisissez-en un autre.")
        profil = Profil.objects.filter(utilisateur=user).first()
        if profil and profil.hopital_id != hopital.id:
            raise CommandError(f"Cet identifiant appartient déjà à l'hôpital {profil.hopital.code}.")
        user.is_staff = True
        user.is_superuser = False
        user.set_password(mdp)
        user.save()
        role = "admin" if admin else "utilisateur"
        Profil.objects.update_or_create(utilisateur=user, defaults={"hopital": hopital, "role": role})
        libelle = "administrateur" if admin else "utilisateur"
        self.stdout.write(self.style.SUCCESS(
            f"Compte {libelle} {'créé' if cree else 'mis à jour'} : {identifiant} ({hopital.nom})"))
