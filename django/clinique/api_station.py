"""
API REST des capteurs de la station de triage (en plus de MQTT / Node-RED).

Chaque capteur peut envoyer ses données directement à Django en HTTP, avec
l'en-tête  X-API-KEY: <clé API de SON hôpital>.

    POST /api/accueil/scan/        {"uid": "FA8523BE"}                     lecteur RFID (existe déjà)
    POST /api/station/mesure/      {"capteur": "temperature", "temperature": 36.8}
                                   {"capteur": "poids", "poids_kg": 72.4}
                                   {"capteur": "taille", "taille_cm": 172}
    GET  /api/station/resultat/    poids + taille + IMC du patient en cours (pour l'écran de la balance)
    GET  /api/station/patient/     patient actuellement à la station

Les capteurs ne connaissent pas le patient : Django l'attribue au DERNIER patient
dont la carte a été acceptée DANS LE MÊME HÔPITAL (même clé API), s'il a badgé
il y a moins de 5 minutes. Deux hôpitaux peuvent donc mesurer en même temps.
"""
from datetime import timedelta

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import Passage
from .views import cle_api_requise, enregistrer_mesure, lire_json

DUREE_PASSAGE = timedelta(minutes=5)
CHAMPS = {"temperature": "temperature", "poids": "poids_kg", "taille": "taille_cm"}


def passage_en_cours(hopital):
    """Dernière carte acceptée dans cet hôpital il y a moins de 5 minutes (ou None)."""
    dernier = Passage.objects.filter(hopital=hopital).select_related("patient").first()
    if dernier and dernier.accepte and timezone.now() - dernier.horodatage <= DUREE_PASSAGE:
        return dernier
    return None


def sans_patient():
    return JsonResponse({"erreur": "aucun patient badgé (carte RFID) depuis 5 minutes"}, status=409)


@csrf_exempt
@require_POST
@cle_api_requise
def mesure(request):
    data = lire_json(request)
    if data is None:
        return JsonResponse({"erreur": "JSON invalide"}, status=400)
    capteur = data.get("capteur")
    if capteur not in CHAMPS or data.get(CHAMPS[capteur]) in (None, ""):
        return JsonResponse(
            {"erreur": "attendu : capteur = temperature | poids | taille, avec sa valeur"}, status=400
        )
    passage = passage_en_cours(request.hopital)
    if passage is None:
        return sans_patient()
    champ = CHAMPS[capteur]
    return enregistrer_mesure(passage.patient, {champ: data[champ], "source": "station"})


@require_GET
@cle_api_requise
def resultat(request):
    """
    Pour l'écran de la balance. « complet » devient vrai quand le poids ET la
    taille ont été mesurés depuis le badge : l'IMC est alors calculé avec les deux.
    """
    passage = passage_en_cours(request.hopital)
    if passage is None:
        return sans_patient()
    patient = passage.patient
    depuis = patient.mesures.filter(horodatage__gte=passage.horodatage, source="station")
    poids_mesure = depuis.filter(poids_kg__isnull=False).exists()
    taille_mesuree = depuis.filter(taille_cm__isnull=False).exists()
    return JsonResponse({
        "patient_id": patient.code,
        "prenom": patient.prenom,
        "complet": poids_mesure and taille_mesuree,
        "poids_mesure": poids_mesure,
        "taille_mesuree": taille_mesuree,
        "poids_kg": float(patient.poids_kg),
        "taille_cm": patient.taille_cm,
        "imc": patient.imc,
        "categorie_imc": patient.categorie_imc,
    })


@require_GET
@cle_api_requise
def patient_station(request):
    passage = passage_en_cours(request.hopital)
    if passage is None:
        return sans_patient()
    p = passage.patient
    return JsonResponse({"patient_id": p.code, "prenom": p.prenom, "nom": p.nom,
                         "depuis": passage.horodatage.isoformat()})
