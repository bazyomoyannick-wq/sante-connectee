"""
Crée 100 patients fictifs (P0001 à P0100), 6 docteurs, une carte RFID par
patient, des rendez-vous, des consultations et des paiements.

    python manage.py peupler                          # ajoute si l'hôpital n'a aucun patient
    python manage.py peupler --reset                  # efface les données de l'hôpital et recommence
    python manage.py peupler --hopital chu-nord       # plusieurs hôpitaux : lequel peupler

S'il n'existe encore aucun hôpital, « Hôpital principal » est créé avec la clé
API du fichier .env (SANTE_API_KEY).
"""
import random
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from clinique.models import (
    Alerte,
    CarteRFID,
    Consultation,
    Docteur,
    Hopital,
    Mesure,
    Paiement,
    Passage,
    Patient,
    RendezVous,
)

from ._hopital import ajouter_option, choisir_hopital

PRENOMS_F = ["Émilie", "Chloé", "Léa", "Camille", "Sarah", "Amira", "Fatou", "Julie", "Mélanie", "Inès",
             "Gabrielle", "Rosalie", "Nadia", "Aïcha", "Sophie", "Maude", "Océane", "Claire", "Yasmine", "Laurence"]
PRENOMS_M = ["Olivier", "Mathieu", "Samuel", "Karim", "Moussa", "Félix", "Antoine", "Youssef", "Jérôme", "Thomas",
             "William", "Éric", "Daniel", "Ibrahim", "Luc", "Marc", "Nathan", "Hugo", "Didier", "Patrice"]
NOMS = ["Tremblay", "Gagnon", "Roy", "Côté", "Bouchard", "Gauthier", "Morin", "Lavoie", "Fortin", "Gagné",
        "Ouellet", "Pelletier", "Bélanger", "LeBlanc", "Cormier", "Richard", "Diallo", "Traoré", "Benali", "Nguyen",
        "Arsenault", "Boudreau", "Landry", "Robichaud", "Mbarga", "Haddad", "Thibodeau", "Comeau", "Savoie", "Doucet"]
ALLERGIES = ["", "", "", "", "Pénicilline", "Arachides", "Latex", "Sulfamides", "Fruits de mer", "Pollen",
             "Aspirine", "Iode"]
MOTIFS = ["Suivi tension artérielle", "Contrôle annuel", "Renouvellement d'ordonnance", "Bilan sanguin",
          "Suivi post-opératoire", "Consultation fièvre"]
DIAGNOSTICS = ["Hypertension essentielle", "Infection virale", "Bilan normal", "Diabète de type 2 – suivi",
               "Bronchite aiguë", "Lombalgie"]
# Répartition approximative des groupes sanguins (avec rhésus).
GROUPES = [("O", "+", 39), ("A", "+", 36), ("B", "+", 8), ("AB", "+", 3),
           ("O", "-", 7), ("A", "-", 6), ("B", "-", 1), ("AB", "-", 1)]


class Command(BaseCommand):
    help = "Peuple la base avec 100 patients fictifs et leurs données associées."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Efface les données existantes.")
        parser.add_argument("--nombre", type=int, default=100)
        parser.add_argument("--graine", type=int, default=2026, help="Graine aléatoire (reproductible).")
        ajouter_option(parser)

    @transaction.atomic
    def handle(self, *args, **opts):
        if not Hopital.objects.exists():
            Hopital.objects.create(nom="Hôpital principal", code="principal", cle_api=settings.API_KEY)
        hopital = choisir_hopital(opts["hopital"])
        if opts["reset"]:
            # Seulement les données de CET hôpital (les mesures, cartes… suivent leurs patients)
            Passage.objects.filter(hopital=hopital).delete()
            Patient.objects.filter(hopital=hopital).delete()
            Docteur.objects.filter(hopital=hopital).delete()
        elif Patient.objects.filter(hopital=hopital).exists():
            self.stdout.write(self.style.WARNING(f"{hopital.nom} a déjà des patients (utilisez --reset)."))
            return

        # Graine différente par hôpital : noms variés et UID de cartes sans collision
        rng = random.Random(f"{opts['graine']}-{hopital.code}")
        docteurs = [
            Docteur.objects.create(hopital=hopital, prenom=p, nom=n, specialite=s, courriel=f"{p[0].lower()}.{n.lower()}@hopital.exemple")
            for p, n, s in [
                ("Hélène", "Martin", "Médecine générale"),
                ("Rachid", "Benali", "Cardiologie"),
                ("Isabelle", "Leclerc", "Médecine interne"),
                ("Kofi", "Mensah", "Urgence"),
                ("Annie", "Poirier", "Pneumologie"),
                ("Vincent", "Caron", "Gériatrie"),
            ]
        ]

        poids_groupes = [g[2] for g in GROUPES]
        maintenant = timezone.now()
        for i in range(1, opts["nombre"] + 1):
            sexe = rng.choice("FM")
            prenom = rng.choice(PRENOMS_F if sexe == "F" else PRENOMS_M)
            age = rng.randint(18, 92)
            naissance = date.today() - timedelta(days=age * 365 + rng.randint(0, 364))
            taille = rng.randint(152, 178) if sexe == "F" else rng.randint(163, 192)
            imc_cible = rng.uniform(18, 36)
            poids = Decimal(str(round(imc_cible * (taille / 100) ** 2, 1)))
            groupe, rhesus, _ = rng.choices(GROUPES, weights=poids_groupes)[0]
            patient = Patient.objects.create(
                hopital=hopital,
                code=f"P{i:04d}",
                prenom=prenom,
                nom=rng.choice(NOMS),
                date_naissance=naissance,
                sexe=sexe,
                taille_cm=taille,
                poids_kg=poids,
                groupe_sanguin=groupe,
                rhesus=rhesus,
                allergies=rng.choice(ALLERGIES),
                chambre=f"{rng.choice('ABC')}-{rng.randint(1, 3)}{rng.randint(0, 2)}{rng.randint(1, 9)}",
                medecin=rng.choice(docteurs),
            )
            uid = "".join(rng.choice("0123456789ABCDEF") for _ in range(8))
            while CarteRFID.objects.filter(uid=uid).exists():
                uid = "".join(rng.choice("0123456789ABCDEF") for _ in range(8))
            CarteRFID.objects.create(uid=uid, patient=patient)

            if rng.random() < 0.6:
                RendezVous.objects.create(
                    patient=patient,
                    docteur=patient.medecin,
                    date_heure=maintenant + timedelta(days=rng.randint(1, 45), hours=rng.randint(0, 8)),
                    motif=rng.choice(MOTIFS),
                )
            for _ in range(rng.randint(0, 3)):
                c = Consultation.objects.create(
                    patient=patient,
                    docteur=rng.choice(docteurs),
                    date=maintenant - timedelta(days=rng.randint(5, 400)),
                    diagnostic=rng.choice(DIAGNOSTICS),
                )
                Paiement.objects.create(
                    consultation=c,
                    montant=Decimal(rng.choice(["0.00", "45.00", "85.00", "120.00"])),
                    mode=rng.choice(["carte", "comptant", "assurance"]),
                    date=c.date,
                )

        self.stdout.write(self.style.SUCCESS(
            f"{hopital.nom} : {hopital.patients.count()} patients, {hopital.docteurs.count()} docteurs, "
            f"{CarteRFID.objects.filter(patient__hopital=hopital).count()} cartes RFID."
        ))
        self.stdout.write(f"Associez votre vraie carte : python manage.py associer_carte <UID> P0001 --hopital {hopital.code}")
