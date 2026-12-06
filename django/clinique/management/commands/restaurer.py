"""
Restaure la base à partir d'une sauvegarde faite par « sauvegarder ».

    python manage.py sauvegarder --liste
    python manage.py restaurer C:\\sante_connectee\\sauvegardes\\sante_2026-11-29_020000.sql --oui

⚠️ Remplace TOUTES les données actuelles (tous les hôpitaux) par celles de la sauvegarde.
Arrêtez d'abord le serveur (fenêtre demarrer.bat). Une sauvegarde de sécurité de l'état
actuel est faite juste avant, au cas où.
"""
import subprocess
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from .sauvegarder import connexion, outil_postgres


class Command(BaseCommand):
    help = "Restaure la base depuis un fichier .sql (remplace toutes les données)."

    def add_arguments(self, parser):
        parser.add_argument("fichier")
        parser.add_argument("--oui", action="store_true", help="confirme le remplacement des données")

    def handle(self, *args, fichier, oui, **opts):
        fichier = Path(fichier)
        if not fichier.exists():
            raise CommandError(f"Fichier introuvable : {fichier}")
        if not oui:
            raise CommandError("Toutes les données actuelles seront remplacées. Relancez avec --oui pour confirmer.")
        self.stdout.write("Sauvegarde de sécurité de l'état actuel…")
        call_command("sauvegarder", garder=0, suffixe="_avant_restauration", stdout=self.stdout)
        db, env, args = connexion()
        commande = [outil_postgres("psql"), *args, "-d", db["NAME"], "-v", "ON_ERROR_STOP=1",
                    "--single-transaction", "-q", "-f", str(fichier)]
        resultat = subprocess.run(commande, env=env, capture_output=True, text=True)
        if resultat.returncode != 0:
            raise CommandError(f"Restauration annulée (rien n'a changé) : {resultat.stderr.strip()[:500]}")
        self.stdout.write(self.style.SUCCESS(f"Base restaurée depuis {fichier.name}."))
