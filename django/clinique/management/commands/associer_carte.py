"""
Associe une vraie carte RFID (lue sur le RC522) à un patient.

    python manage.py associer_carte 9A3F12C4 P0001
    python manage.py associer_carte 9A3F12C4 P0001 --hopital chu-nord     # plusieurs hôpitaux
"""
from django.core.management.base import BaseCommand, CommandError

from clinique.models import CarteRFID, Patient, normaliser_uid

from ._hopital import ajouter_option, choisir_hopital


class Command(BaseCommand):
    help = "Associe l'UID d'une carte RFID à un patient (remplace l'ancienne association)."

    def add_arguments(self, parser):
        parser.add_argument("uid")
        parser.add_argument("patient_id")
        ajouter_option(parser)

    def handle(self, *args, uid, patient_id, hopital, **opts):
        hopital = choisir_hopital(hopital)
        uid = normaliser_uid(uid)
        if len(uid) < 8:
            raise CommandError("UID invalide : 8 caractères hexadécimaux minimum (ex. 9A3F12C4).")
        patient = Patient.objects.filter(hopital=hopital, code=patient_id.upper()).first()
        if patient is None:
            raise CommandError(f"Patient {patient_id} introuvable dans {hopital.nom}.")
        existante = CarteRFID.objects.select_related("patient__hopital").filter(uid=uid).first()
        if existante and existante.patient.hopital_id != hopital.id:
            raise CommandError(f"La carte {uid} appartient déjà à {existante.patient.hopital.nom} "
                               f"({existante.patient.code}).")
        carte, cree = CarteRFID.objects.update_or_create(uid=uid, defaults={"patient": patient, "active": True})
        verbe = "créée" if cree else "réassignée"
        self.stdout.write(self.style.SUCCESS(f"Carte {carte.uid} {verbe} → {patient}"))
