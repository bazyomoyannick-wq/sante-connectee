"""
Séparation des hôpitaux (« multi-établissements »).

Chaque compte a un Profil qui le rattache à UN hôpital avec un rôle :
    admin        administrateur de l'hôpital (gère comptes, patients, cartes, logo…)
    utilisateur  personnel soignant
    patient      compte de l'application « Mon dossier »
Chaque ESP32 envoie la clé API de son hôpital : c'est elle qui désigne l'hôpital.

Règle unique : toute requête lit request.hopital (fixé par les décorateurs
personnel_requis / cle_api_requise) et ne touche QUE les données de cet hôpital.
"""
from .models import Hopital, Profil


def profil_de(user):
    if user is None or not user.is_authenticated:
        return None
    try:
        return user.profil
    except Profil.DoesNotExist:
        return None


def hopital_de(user):
    profil = profil_de(user)
    return profil.hopital if profil else None


def est_personnel(user):
    profil = profil_de(user)
    return bool(profil and profil.est_personnel and user.is_active)


def est_admin(user):
    profil = profil_de(user)
    return bool(profil and profil.role == "admin" and user.is_active)


def hopital_par_cle(cle):
    if not cle:
        return None
    return Hopital.objects.filter(cle_api=cle).first()


def hopital_par_code(code):
    if not code:
        return None
    return Hopital.objects.filter(code=code).first()


def hopital_contexte(request):
    """Processeur de contexte : l'hôpital affiché (nom, couleur, logo) dans toutes les pages."""
    profil = profil_de(request.user)
    hopital = profil.hopital if profil else hopital_par_code(request.GET.get("h"))
    return {"hopital": hopital, "profil": profil}
