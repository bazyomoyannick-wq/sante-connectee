"""
Crée (ou réinitialise) le compte de l'application mobile d'un patient.

    python manage.py creer_compte_patient P0001 yannick
    python manage.py creer_compte_patient P0001 yannick --mdp MonMotDePasse2026
    python manage.py creer_compte_patient P0001 alice --hopital chu-nord      # plusieurs hôpitaux

Sans --mdp, un mot de passe est généré et affiché : remettez-le au patient.
"""
import secrets
import string

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from clinique.models import Patient, Profil

from ._hopital import ajouter_option, choisir_hopital


def mot_de_passe_lisible(longueur=10):
    # sans caractères ambigus (0/O, 1/l/I) ni caractères spéciaux (claviers différents)
    alphabet = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1lI")
    return "".join(secrets.choice(alphabet) for _ in range(longueur))


class Command(BaseCommand):
    help = "Crée ou réinitialise le compte « Mon dossier » d'un patient."

    def add_arguments(self, parser):
        parser.add_argument("patient_id", help="ex. P0001")
        parser.add_argument("identifiant", help="nom d'utilisateur pour se connecter")
        parser.add_argument("--mdp", help="mot de passe (sinon généré)")
        ajouter_option(parser)

    def handle(self, *args, patient_id, identifiant, mdp, hopital, **opts):
        hopital = choisir_hopital(hopital)
        patient = Patient.objects.filter(hopital=hopital, code=patient_id.upper()).first()
        if patient is None:
            raise CommandError(f"Patient {patient_id} introuvable dans {hopital.nom}.")

        utilisateur = User.objects.filter(username=identifiant).first()
        profil = Profil.objects.filter(utilisateur=utilisateur).first() if utilisateur else None
        if utilisateur and (utilisateur.is_staff or (profil and profil.role != "patient")):
            raise CommandError("Cet identifiant appartient au personnel : choisissez-en un autre.")
        if profil and profil.hopital_id != hopital.id:
            raise CommandError(f"Cet identifiant appartient déjà à l'hôpital {profil.hopital.code}.")
        autre = Patient.objects.filter(utilisateur=utilisateur).exclude(pk=patient.pk).first() if utilisateur else None
        if autre:
            raise CommandError(f"L'identifiant « {identifiant} » est déjà lié au patient {autre.code}.")

        if utilisateur is None:
            utilisateur = User(username=identifiant, first_name=patient.prenom, last_name=patient.nom)
        mdp = mdp or mot_de_passe_lisible()
        utilisateur.set_password(mdp)
        utilisateur.save()
        Profil.objects.update_or_create(utilisateur=utilisateur, defaults={"hopital": hopital, "role": "patient"})

        # Un seul compte par patient : l'ancien compte éventuel est détaché
        patient.utilisateur = utilisateur
        patient.save(update_fields=["utilisateur"])

        self.stdout.write(self.style.SUCCESS(f"Compte prêt pour {patient} :"))
        self.stdout.write(f"  Identifiant  : {identifiant}")
        self.stdout.write(f"  Mot de passe : {mdp}")
        self.stdout.write("  Adresse      : http://<IP du Raspberry Pi>:8000/mon-dossier/")
