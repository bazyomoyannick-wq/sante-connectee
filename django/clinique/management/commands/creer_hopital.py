"""
Crée un hôpital et son premier administrateur (installation d'un nouvel établissement).

    python manage.py creer_hopital "CHU Nord" chu-nord --admin admin.nord --mdp NordAdmin2026
    python manage.py creer_hopital "Clinique Sud" clinique-sud --couleur "#8a1c2b" --admin admin.sud --mdp SudAdmin2026

Affiche la clé API à copier dans les ESP32 de cet hôpital (API_KEY).
Ensuite, l'administrateur gère tout le reste (comptes, patients, cartes, logo)
dans /admin/ et ne voit jamais les données des autres hôpitaux.

    python manage.py creer_hopital --liste           # liste les hôpitaux et leurs clés
"""
import re

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from clinique.models import Hopital, Profil


class Command(BaseCommand):
    help = "Crée un hôpital (nom, code, couleur, clé API) et son administrateur."

    def add_arguments(self, parser):
        parser.add_argument("nom", nargs="?")
        parser.add_argument("code", nargs="?", help="code court sans espace, ex. chu-nord")
        parser.add_argument("--couleur", default="#0f5c63", help="couleur principale #RRGGBB")
        parser.add_argument("--cle", help="clé API imposée (sinon générée)")
        parser.add_argument("--admin", help="identifiant de l'administrateur de l'hôpital")
        parser.add_argument("--mdp", help="mot de passe de l'administrateur (8 caractères min.)")
        parser.add_argument("--liste", action="store_true", help="affiche les hôpitaux existants")

    def handle(self, *args, **o):
        if o["liste"]:
            for h in Hopital.objects.all():
                nb = h.patients.count()
                self.stdout.write(f"{h.code:<16} {h.nom:<28} {h.couleur}  {nb:>4} patients  clé API : {h.cle_api}")
            return
        if not (o["nom"] and o["code"] and o["admin"] and o["mdp"]):
            raise CommandError('Usage : creer_hopital "Nom" code --admin identifiant --mdp MotDePasse')
        if not re.fullmatch(r"[a-z0-9-]+", o["code"]):
            raise CommandError("Code : lettres minuscules, chiffres et tirets seulement (ex. chu-nord).")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", o["couleur"]):
            raise CommandError("Couleur au format #RRGGBB (ex. #8a1c2b).")
        if len(o["mdp"]) < 8:
            raise CommandError("Mot de passe trop court (8 caractères minimum).")
        if Hopital.objects.filter(code=o["code"]).exists():
            raise CommandError(f"Le code « {o['code']} » est déjà utilisé.")
        if o["cle"] and Hopital.objects.filter(cle_api=o["cle"]).exists():
            raise CommandError("Cette clé API est déjà utilisée par un autre hôpital.")
        if User.objects.filter(username=o["admin"]).exists():
            raise CommandError(f"L'identifiant « {o['admin']} » existe déjà : choisissez-en un autre.")

        with transaction.atomic():
            hopital = Hopital(nom=o["nom"], code=o["code"], couleur=o["couleur"])
            if o["cle"]:
                hopital.cle_api = o["cle"]
            hopital.save()
            user = User.objects.create_user(o["admin"], password=o["mdp"], is_staff=True)
            Profil.objects.create(utilisateur=user, hopital=hopital, role="admin")

        self.stdout.write(self.style.SUCCESS(f"Hôpital créé : {hopital.nom} ({hopital.code})"))
        self.stdout.write(f"  Administrateur : {user.username}")
        self.stdout.write(f"  Connexion      : http://<IP du serveur>:8000/connexion/?h={hopital.code}")
        self.stdout.write(f"  Clé API ESP32  : {hopital.cle_api}")
