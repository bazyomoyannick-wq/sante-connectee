"""
Sécurité du « niveau 1 » (proche d'un vrai hôpital) :

* journal des consultations : qui a ouvert quel dossier, quand (table acces_dossiers) ;
* verrouillage : 5 mots de passe erronés en 15 min → identifiant bloqué 15 min
  (pages du personnel, « Mon dossier » et /admin/) ;
* déconnexion automatique après INACTIVITE_MINUTES sans action (15 par défaut).
  Les rafraîchissements automatiques (page Accueil, tableau de bord) ne comptent
  pas comme une action : un poste laissé ouvert finit par se fermer.
"""
import time
from datetime import timedelta

from django import forms
from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.forms import AuthenticationForm
from django.http import JsonResponse
from django.shortcuts import redirect
from django.utils import timezone

from .models import AccesDossier, VerrouConnexion

ECHECS_MAX = 5
FENETRE = timedelta(minutes=15)
DUREE_BLOCAGE = timedelta(minutes=15)


# ---------------------------------------------------------------- journal des consultations

def adresse_ip(request):
    return request.META.get("REMOTE_ADDR") if request is not None else None


def journaliser_acces(request, patient, action, details="", dedoublonner_s=60):
    """Inscrit un accès au dossier (un même accès répété dans la minute n'est noté qu'une fois)."""
    user = getattr(request, "user", None)
    nom = user.get_username() if user is not None and user.is_authenticated else "anonyme"
    recent = AccesDossier.objects.filter(
        utilisateur=nom, patient=patient, action=action, details=details,
        horodatage__gte=timezone.now() - timedelta(seconds=dedoublonner_s),
    )
    if dedoublonner_s and recent.exists():
        return
    AccesDossier.objects.create(
        hopital_id=patient.hopital_id, patient=patient, patient_code=patient.code,
        utilisateur=nom, action=action, details=details[:200], ip=adresse_ip(request),
    )


# ---------------------------------------------------------------- verrouillage

class BackendAvecVerrou(ModelBackend):
    """Authentification Django + compteur d'échecs par identifiant (même inconnu)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if not username:
            return None
        cle = username.strip().lower()
        verrou = VerrouConnexion.objects.filter(identifiant=cle).first()
        if verrou and verrou.est_bloque:
            if request is not None:
                request.compte_bloque = verrou.bloque_jusqua
            return None

        user = super().authenticate(request, username=username, password=password, **kwargs)
        maintenant = timezone.now()
        if user is not None:
            if verrou:
                verrou.delete()
            return user

        verrou = verrou or VerrouConnexion(identifiant=cle)
        if not verrou.premier_echec or maintenant - verrou.premier_echec > FENETRE:
            verrou.premier_echec, verrou.echecs = maintenant, 0
        verrou.echecs += 1
        if verrou.echecs >= ECHECS_MAX:
            verrou.bloque_jusqua = maintenant + DUREE_BLOCAGE
            verrou.echecs, verrou.premier_echec = 0, None
            if request is not None:
                request.compte_bloque = verrou.bloque_jusqua
        elif request is not None:
            request.essais_restants = ECHECS_MAX - verrou.echecs
        verrou.save()
        return None


class FormulaireConnexion(AuthenticationForm):
    """Formulaire de connexion qui explique le blocage et le nombre d'essais restants."""

    def clean(self):
        try:
            return super().clean()
        except forms.ValidationError:
            bloque = getattr(self.request, "compte_bloque", None)
            if bloque:
                heure = timezone.localtime(bloque).strftime("%H h %M")
                raise forms.ValidationError(
                    f"Trop d'essais : ce compte est bloqué jusqu'à {heure}. "
                    "Un administrateur peut le débloquer plus tôt.", code="bloque")
            restants = getattr(self.request, "essais_restants", None)
            message = "Identifiant ou mot de passe incorrect."
            if restants is not None and restants <= 3:
                message += f" Encore {restants} essai(s) avant le blocage du compte."
            raise forms.ValidationError(message, code="invalid_login")


# ---------------------------------------------------------------- déconnexion automatique

def est_automatique(request):
    """Requêtes envoyées seules par une page (rafraîchissement) : ne prolongent pas la session."""
    return (request.path == "/api/accueil/dernier/"
            or request.GET.get("auto") == "1"
            or request.path.startswith("/static/"))


class InactiviteMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            limite = getattr(settings, "INACTIVITE_MINUTES", 15) * 60
            maintenant = time.time()
            derniere = request.session.get("derniere_activite")
            if derniere and maintenant - derniere > limite:
                logout(request)
                if request.path.startswith("/api/"):
                    return JsonResponse({"erreur": "session expirée (inactivité)"}, status=401)
                if request.path.startswith("/mon-dossier/"):
                    return redirect("/mon-dossier/connexion/?expiree=1")
                if request.path.startswith("/admin/"):
                    return redirect(f"/admin/login/?next={request.path}")
                return redirect(f"/connexion/?expiree=1&next={request.path}")
            if derniere is None or not est_automatique(request):
                request.session["derniere_activite"] = maintenant
        return self.get_response(request)
