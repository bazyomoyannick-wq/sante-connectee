"""
Sauvegarde complète de la base (tous les hôpitaux) dans un fichier .sql daté.

    python manage.py sauvegarder                      # dans C:\\sante_connectee\\sauvegardes (14 gardées)
    python manage.py sauvegarder --garder 30
    python manage.py sauvegarder --liste              # sauvegardes existantes

Le fichier contient de quoi tout reconstruire (--clean : il efface puis recrée les
tables). Restauration : python manage.py restaurer <fichier> --oui
Planification chaque nuit sous Windows : voir sauvegarder.bat (Planificateur de tâches).
"""
import glob
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


def outil_postgres(nom):
    """Trouve pg_dump / psql : dans le PATH, sinon dans C:\\Program Files\\PostgreSQL\\<version>\\bin."""
    chemin = shutil.which(nom)
    if chemin:
        return chemin
    candidats = glob.glob(rf"C:\Program Files\PostgreSQL\*\bin\{nom}.exe")
    candidats.sort(key=lambda c: int(Path(c).parts[-3]) if Path(c).parts[-3].isdigit() else 0)
    if candidats:
        return candidats[-1]
    raise CommandError(f"{nom} introuvable : installez PostgreSQL ou ajoutez son dossier bin au PATH.")


def connexion():
    db = settings.DATABASES["default"]
    env = dict(os.environ, PGPASSWORD=str(db.get("PASSWORD", "")), PGCLIENTENCODING="UTF8")
    args = ["-h", db.get("HOST") or "localhost", "-p", str(db.get("PORT") or 5432), "-U", db["USER"]]
    return db, env, args


class Command(BaseCommand):
    help = "Sauvegarde la base PostgreSQL dans un fichier .sql daté et garde les N dernières."

    def add_arguments(self, parser):
        parser.add_argument("--dossier", default=settings.DOSSIER_SAUVEGARDES)
        parser.add_argument("--garder", type=int, default=14, help="nombre de sauvegardes conservées")
        parser.add_argument("--liste", action="store_true")
        parser.add_argument("--suffixe", default="", help="ajouté au nom du fichier")

    def handle(self, *args, dossier, garder, liste, suffixe, **opts):
        dossier = Path(dossier)
        dossier.mkdir(parents=True, exist_ok=True)
        if liste:
            for f in sorted(dossier.glob("sante_*.sql")):
                self.stdout.write(f"{f.name}   {f.stat().st_size // 1024} Ko")
            return
        db, env, args = connexion()
        if "postgresql" not in db["ENGINE"]:
            raise CommandError("La sauvegarde automatique est prévue pour PostgreSQL.")

        fichier = dossier / f"sante_{datetime.now():%Y-%m-%d_%H%M%S}{suffixe}.sql"
        commande = [outil_postgres("pg_dump"), *args, "--clean", "--if-exists", "--no-owner",
                    "-f", str(fichier), db["NAME"]]
        resultat = subprocess.run(commande, env=env, capture_output=True, text=True)
        if resultat.returncode != 0:
            fichier.unlink(missing_ok=True)
            raise CommandError(f"pg_dump a échoué : {resultat.stderr.strip()}")

        # rotation : seulement les sauvegardes régulières (pas celles faites avant une restauration)
        regulieres = sorted(f for f in dossier.glob("sante_*.sql") if "avant" not in f.name)
        anciennes = regulieres[:-garder] if garder > 0 else []
        for f in anciennes:
            f.unlink()
        taille = fichier.stat().st_size // 1024
        self.stdout.write(self.style.SUCCESS(f"Sauvegarde : {fichier} ({taille} Ko)"))
        if anciennes:
            self.stdout.write(f"{len(anciennes)} ancienne(s) sauvegarde(s) supprimée(s) (on en garde {garder}).")
