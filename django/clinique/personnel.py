"""
Règles du côté du personnel (pages web) :

* comptes et rôles : chaque page exige une connexion, et chaque compte appartient
  à UN hôpital (Profil). Il ne voit que les données de son hôpital.
    - utilisateur (personnel soignant)  : consulte, saisit une mesure, acquitte une alerte
    - administrateur de l'hôpital       : en plus, supprime des mesures, voit l'historique
                                          des suppressions et gère son hôpital dans /admin/
  Les comptes patients (application « Mon dossier ») n'ont pas accès à ces pages.
* vérification des données : la saisie manuelle est contrôlée dans le navigateur
  (min/max HTML) ET par le serveur (mêmes règles que l'API des capteurs).
* retour (feedback) : chaque action affiche un message de succès ou d'erreur.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .securite import FormulaireConnexion, journaliser_acces
from .hopitaux import est_admin, est_personnel, hopital_de, profil_de
from .models import Mesure, Patient, Suppression

URL_CONNEXION = "/connexion/"


def personnel_requis(vue):
    """Page réservée au personnel (utilisateur ou administrateur)."""

    @wraps(vue)
    def enveloppe(request, *args, **kwargs):
        if not request.user.is_authenticated:
            if request.path.startswith("/api/"):
                return JsonResponse({"erreur": "connexion requise"}, status=401)
            messages.info(request, "Connectez-vous pour accéder à cette page.")
            return redirect(f"{URL_CONNEXION}?next={request.get_full_path()}")
        if not est_personnel(request.user):
            if request.path.startswith("/api/"):
                return JsonResponse({"erreur": "accès réservé au personnel"}, status=403)
            return render(request, "clinique/refuse.html",
                          {"raison": "Cette page est réservée au personnel de l'hôpital."}, status=403)
        request.hopital = hopital_de(request.user)
        return vue(request, *args, **kwargs)

    return enveloppe


def admin_requis(vue):
    """Action réservée à l'administrateur."""

    @wraps(vue)
    @personnel_requis
    def enveloppe(request, *args, **kwargs):
        if not est_admin(request.user):
            return render(request, "clinique/refuse.html",
                          {"raison": "Seul un administrateur peut effectuer cette action."}, status=403)
        return vue(request, *args, **kwargs)

    return enveloppe


class Connexion(auth_views.LoginView):
    template_name = "clinique/connexion.html"
    authentication_form = FormulaireConnexion
    redirect_authenticated_user = False

    def form_valid(self, form):
        if not est_personnel(form.get_user()):
            form.add_error(None, "Ce compte n'a pas accès aux pages du personnel. "
                                 "Les patients utilisent l'application « Mon dossier ».")
            return self.form_invalid(form)
        reponse = super().form_valid(form)
        profil = profil_de(self.request.user)
        messages.success(self.request, f"Bienvenue {self.request.user.get_username()} "
                                       f"({profil.hopital} – rôle : {profil.get_role_display().lower()}).")
        return reponse


class Deconnexion(auth_views.LogoutView):
    next_page = URL_CONNEXION


@require_POST
@personnel_requis
def saisir_mesure(request, code):
    """Saisie manuelle par le personnel : mêmes contrôles que l'API des capteurs."""
    from .views import enregistrer_mesure

    patient = get_object_or_404(Patient, hopital=request.hopital, code=code)
    donnees = {k: request.POST.get(k) for k in ("temperature", "poids_kg", "taille_cm", "systolique", "diastolique")}
    donnees = {k: v.replace(",", ".") for k, v in donnees.items() if v not in (None, "")}
    if "systolique" in donnees and "diastolique" not in donnees or "diastolique" in donnees and "systolique" not in donnees:
        messages.error(request, "La tension demande les deux valeurs : systolique et diastolique.")
        return redirect("fiche_patient", code=code)
    donnees["source"] = "manuel"
    reponse = enregistrer_mesure(patient, donnees, saisie_par=request.user.get_username())
    import json
    contenu = json.loads(reponse.content)
    if reponse.status_code == 201:
        message = "Mesure enregistrée."
        if contenu.get("nouvelles_alertes"):
            message += " Alerte : " + ", ".join(a["message"] for a in contenu["nouvelles_alertes"])
        messages.success(request, message)
        journaliser_acces(request, patient, "modification", "mesure saisie à la main", dedoublonner_s=0)
    else:
        messages.error(request, f"Mesure refusée ({reponse.status_code}) : {contenu.get('erreur')}")
    return redirect("fiche_patient", code=code)


@require_POST
@admin_requis
def supprimer_mesure(request, pk):
    mesure = get_object_or_404(Mesure.objects.select_related("patient"), pk=pk, patient__hopital=request.hopital)
    code = mesure.patient.code
    description = str(mesure)
    mesure.delete()   # enregistrée automatiquement dans l'historique des suppressions
    messages.success(request, f"Supprimée : {description}. Voir l'historique des suppressions.")
    return redirect("fiche_patient", code=code)


@admin_requis
def historique_suppressions(request):
    return render(request, "clinique/suppressions.html",
                  {"suppressions": Suppression.objects.filter(hopital=request.hopital)[:200]})
