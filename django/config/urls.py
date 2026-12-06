from django.conf import settings
from django.contrib import admin
from django.urls import path, re_path
from django.views.static import serve

from clinique import api_appareils, api_station, espace_patient, gestion, personnel, views

urlpatterns = [
    # Application mobile du patient (installable sur l'écran d'accueil)
    path("mon-dossier/", espace_patient.mon_dossier, name="mon_dossier"),
    path("mon-dossier/historique/", espace_patient.historique, name="historique_patient"),
    path("mon-dossier/connexion/", espace_patient.Connexion.as_view(), name="connexion_patient"),
    path("mon-dossier/deconnexion/", espace_patient.Deconnexion.as_view(), name="deconnexion_patient"),
    path("mon-dossier/manifest.webmanifest", espace_patient.manifeste, name="manifeste"),
    path("mon-dossier/sw.js", espace_patient.service_worker, name="service_worker"),
    path("", views.tableau_de_bord, name="tableau_de_bord"),
    path("accueil/", views.accueil, name="accueil"),
    path("patients/nouveau/", gestion.nouveau_patient, name="nouveau_patient"),
    path("patients/<str:code>/", views.fiche_patient, name="fiche_patient"),
    path("patients/<str:code>/carte/", gestion.ajouter_carte, name="ajouter_carte"),
    path("patients/<str:code>/acces-mon-dossier/", gestion.acces_mon_dossier, name="acces_mon_dossier"),
    path("patients/<str:code>/rendez-vous/", gestion.nouveau_rendez_vous, name="nouveau_rendez_vous"),
    path("patients/<str:code>/valider/", gestion.valider_mesures, name="valider_mesures"),
    path("rendez-vous/", gestion.agenda, name="agenda"),
    path("rendez-vous/<int:pk>/annuler/", gestion.annuler_rendez_vous, name="annuler_rendez_vous"),
    path("acces/", gestion.journal_acces, name="journal_acces"),
    path("connexion/", personnel.Connexion.as_view(), name="connexion"),
    path("deconnexion/", personnel.Deconnexion.as_view(), name="deconnexion"),
    path("patients/<str:code>/mesure/", personnel.saisir_mesure, name="saisir_mesure"),
    path("mesures/<int:pk>/supprimer/", personnel.supprimer_mesure, name="supprimer_mesure"),
    path("suppressions/", personnel.historique_suppressions, name="suppressions"),
    path("alertes/", views.liste_alertes, name="alertes"),
    path("alertes/<int:pk>/acquitter/", views.acquitter_alerte, name="acquitter_alerte"),
    path("passages/", views.journal_passages, name="passages"),
    # API utilisée par Node-RED et par les pages
    path("api/mesures/", views.api_mesure, name="api_mesure"),
    path("api/accueil/scan/", views.api_scan, name="api_scan"),
    path("api/accueil/dernier/", views.api_dernier_passage, name="api_dernier_passage"),
    # API REST des capteurs (alternative à MQTT / Node-RED)
    path("api/station/mesure/", api_station.mesure, name="api_station_mesure"),
    path("api/station/resultat/", api_station.resultat, name="api_station_resultat"),
    path("api/station/patient/", api_station.patient_station, name="api_station_patient"),
    # Appairage des équipements achetés (code d'activation → clé de l'appareil)
    path("api/appareils/activer/", api_appareils.activer, name="api_appareil_activer"),
    path("api/appareils/moi/", api_appareils.moi, name="api_appareil_moi"),
    path("api/patients/<str:code>/", views.api_patient, name="api_patient"),
    path("api/patients/<str:code>/historique/", views.api_historique, name="api_historique"),
    path("admin/", admin.site.urls),
    # Logos des hôpitaux (servis par Django, aussi avec DEBUG=0)
    re_path(r"^media/(?P<path>logos/[\w.\-]+)$", serve, {"document_root": settings.MEDIA_ROOT}),
]
