"""
Appairage des équipements (ESP32) avec l'hôpital qui les a achetés.

    POST /api/appareils/activer/   {"code": "K7M2-PQ9R", "mac": "24:6F:28:AA:BB:CC", "type": "balance"}
         → 201 {"cle": "<jeton de l'appareil>", "hopital": "Clinique Sud", "appareil": "Balance triage 1"}
         → 400 JSON invalide / code manquant
         → 404 code inconnu, déjà utilisé ou expiré
         → 409 le code a été créé pour un autre type d'appareil
    GET  /api/appareils/moi/        (X-API-KEY: <jeton>)  → 200 {appareil, hopital} | 401

Pas de clé API pour /activer/ : c'est le code d'activation (8 caractères, usage
unique, valable 7 jours) qui prouve que l'appareil appartient à l'hôpital.
"""
import secrets

from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .models import ALPHABET_CODE, Appareil
from .views import cle_api_requise, lire_json


def normaliser_code(code):
    return "".join(c for c in str(code).upper() if c in ALPHABET_CODE)


@csrf_exempt
@require_POST
def activer(request):
    data = lire_json(request)
    if data is None:
        return JsonResponse({"erreur": "JSON invalide"}, status=400)
    code = normaliser_code(data.get("code", ""))
    if len(code) != 8:
        return JsonResponse({"erreur": "code d'activation manquant (8 caractères)"}, status=400)

    appareil = Appareil.objects.select_related("hopital").filter(code_activation=code, actif=True).first()
    if appareil is None or not appareil.code_valide:
        return JsonResponse({"erreur": "code inconnu, déjà utilisé ou expiré"}, status=404)
    type_recu = data.get("type")
    if type_recu and type_recu != appareil.type:
        return JsonResponse(
            {"erreur": f"ce code est prévu pour : {appareil.get_type_display()}"}, status=409)

    appareil.jeton = secrets.token_urlsafe(32)
    appareil.mac = str(data.get("mac", ""))[:17]
    appareil.code_activation = None          # usage unique
    appareil.active_le = appareil.derniere_connexion = timezone.now()
    appareil.derniere_ip = request.META.get("REMOTE_ADDR")
    appareil.save()
    return JsonResponse(
        {"ok": True, "cle": appareil.jeton, "hopital": appareil.hopital.nom,
         "appareil": appareil.nom, "type": appareil.type},
        status=201,
    )


@require_GET
@cle_api_requise
def moi(request):
    """L'ESP32 vérifie sa clé au démarrage (et affiche le nom de son hôpital)."""
    appareil = getattr(request, "appareil", None)
    return JsonResponse({
        "hopital": request.hopital.nom,
        "appareil": appareil.nom if appareil else None,
        "type": appareil.type if appareil else None,
    })
