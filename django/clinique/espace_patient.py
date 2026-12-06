"""
Espace patient « Mon dossier » : application web pour téléphone (installable, PWA).

Règle de sécurité : un patient connecté ne voit QUE son propre dossier.
Aucune vue de ce module ne reçoit d'identifiant de patient dans l'URL :
le patient est toujours déduit du compte connecté (request.user.patient).
"""
from datetime import timedelta
from functools import wraps

from django.contrib.auth import views as auth_views
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .models import Patient
from .securite import FormulaireConnexion, journaliser_acces

URL_CONNEXION = "/mon-dossier/connexion/"


def patient_connecte(vue):
    """Exige une connexion ET un dossier patient lié au compte."""

    @wraps(vue)
    def enveloppe(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(f"{URL_CONNEXION}?next={request.path}")
        patient = Patient.objects.filter(utilisateur=request.user).select_related("medecin").first()
        if patient is None:
            return render(request, "clinique/mobile/sans_dossier.html", status=403)
        return vue(request, patient, *args, **kwargs)

    return enveloppe


def etat_global(patient, alertes):
    """vert / orange / rouge, avec une phrase simple pour le patient."""
    if any(a.niveau == "critique" for a in alertes):
        return "rouge", "Une valeur demande votre attention. Contactez la clinique."
    if alertes:
        return "orange", "Une valeur est à surveiller."
    if patient.imc is not None and (patient.imc < 18.5 or patient.imc >= 25):
        return "orange", "Votre IMC est en dehors de la zone recommandée."
    return "vert", "Tout va bien."


def couleur_imc(imc):
    if imc is None:
        return ""
    if imc < 16 or imc >= 40:          # maigreur sévère ou obésité morbide
        return "rouge"
    if imc < 18.5 or imc >= 25:
        return "orange"
    return "vert"


@never_cache
@patient_connecte
def mon_dossier(request, patient):
    journaliser_acces(request, patient, "mon_dossier")
    mesures = patient.mesures.filter(validee=True)    # le patient ne voit que les mesures validées
    m_temp = mesures.filter(temperature__isnull=False).first()
    m_tension = mesures.filter(systolique__isnull=False).first()
    m_poids = mesures.filter(poids_kg__isnull=False).first()
    alertes = list(patient.alertes.filter(acquittee=False)[:5])
    etat, phrase = etat_global(patient, alertes)
    return render(
        request,
        "clinique/mobile/mon_dossier.html",
        {
            "patient": patient,
            "etat": etat,
            "phrase": phrase,
            "couleur_imc": couleur_imc(patient.imc),
            "m_temp": m_temp,
            "m_tension": m_tension,
            "m_poids": m_poids,
            "derniere": mesures.first(),
            "rendez_vous": patient.rendez_vous.filter(date_heure__gte=timezone.now()).select_related("docteur")[:3],
            "alertes": alertes,
            "maintenant": timezone.now(),
        },
    )


@never_cache
@patient_connecte
def historique(request, patient):
    """Données des graphiques (30 jours) : uniquement celles du patient connecté."""
    depuis = timezone.now() - timedelta(days=30)
    mesures = patient.mesures.filter(horodatage__gte=depuis, validee=True).order_by("horodatage")
    return JsonResponse(
        {
            "poids": [
                {"t": m.horodatage.isoformat(), "v": float(m.poids_kg)}
                for m in mesures if m.poids_kg is not None
            ],
            "temperature": [
                {"t": m.horodatage.isoformat(), "v": float(m.temperature)}
                for m in mesures if m.temperature is not None
            ],
        }
    )


class Connexion(auth_views.LoginView):
    template_name = "clinique/mobile/connexion.html"
    authentication_form = FormulaireConnexion
    redirect_authenticated_user = True

    def get_success_url(self):
        return self.get_redirect_url() or "/mon-dossier/"


class Deconnexion(auth_views.LogoutView):
    next_page = URL_CONNEXION


# ---------------------------------------------------------------- PWA

def manifeste(request):
    """Décrit l'application au téléphone (nom, icône, couleurs, plein écran)."""
    from .hopitaux import hopital_de

    hopital = hopital_de(request.user)
    return JsonResponse(
        {
            "name": f"{hopital.nom if hopital else 'Santé connectée'} – Mon dossier",
            "short_name": "Mon dossier",
            "description": "Suivez vos mesures de santé et vos rendez-vous.",
            "start_url": "/mon-dossier/",
            "scope": "/mon-dossier/",
            "display": "standalone",
            "orientation": "portrait",
            "background_color": "#f4f2ee",
            "theme_color": hopital.couleur if hopital else "#0f5c63",
            "lang": "fr-CA",
            "icons": [
                {"src": static("clinique/icones/icone-192.png"), "sizes": "192x192", "type": "image/png"},
                {"src": static("clinique/icones/icone-512.png"), "sizes": "512x512", "type": "image/png"},
                {"src": static("clinique/icones/icone-512.png"), "sizes": "512x512", "type": "image/png",
                 "purpose": "maskable"},
            ],
        },
        content_type="application/manifest+json",
    )


SERVICE_WORKER = """
// Service worker de « Mon dossier » : garde une copie de la dernière page
// consultée pour l'afficher sans réseau (réseau d'abord, copie en secours).
const CACHE = "mon-dossier-v1";

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", event => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (!url.pathname.startsWith("/mon-dossier/") && !url.pathname.startsWith("/static/")) return;
  if (url.pathname.startsWith("/mon-dossier/connexion") || url.pathname.startsWith("/mon-dossier/deconnexion")) return;

  event.respondWith(
    fetch(req)
      .then(rep => {
        if (rep.ok && !rep.redirected) {
          const copie = rep.clone();
          caches.open(CACHE).then(c => c.put(req, copie));
        }
        return rep;
      })
      .catch(() => caches.match(req).then(r => r || new Response(
        "<h1>Hors ligne</h1><p>Reconnectez-vous au réseau pour voir votre dossier.</p>",
        { headers: { "Content-Type": "text/html; charset=utf-8" } })))
  );
});

// À la déconnexion, on efface les copies (le téléphone peut être partagé).
self.addEventListener("message", e => {
  if (e.data === "effacer") caches.delete(CACHE);
});
"""


def service_worker(request):
    reponse = HttpResponse(SERVICE_WORKER, content_type="application/javascript")
    reponse["Service-Worker-Allowed"] = "/mon-dossier/"
    reponse["Cache-Control"] = "no-cache"
    return reponse
