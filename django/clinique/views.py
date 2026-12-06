import json
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.db.models import Count, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .analyse import evaluer, niveau_global, tendance
from django.contrib import messages

from .hopitaux import hopital_par_cle
from .models import Alerte, Appareil, CarteRFID, Mesure, Passage, Patient, normaliser_uid
from .formulaires import FormulaireRendezVous
from .hopitaux import est_admin
from .personnel import personnel_requis
from .securite import journaliser_acces

# Une alerte du même type n'est pas répétée tant que la précédente
# n'est pas acquittée et qu'elle date de moins de 10 minutes.
DELAI_ANTI_REPETITION = timedelta(minutes=10)


# ---------------------------------------------------------------- utilitaires

def cle_api_requise(vue):
    @wraps(vue)
    def enveloppe(request, *args, **kwargs):
        # Deux sortes de clés :
        #  - la clé d'un APPAREIL activé (reçue avec son code d'activation) : on sait
        #    quel appareil parle, et le désactiver coupe son seul accès ;
        #  - la clé de l'HÔPITAL (Node-RED, simulateur, anciens ESP32).
        cle = request.headers.get("X-API-KEY")
        appareil = None
        if cle:
            appareil = Appareil.objects.select_related("hopital").filter(jeton=cle, actif=True).first()
        if appareil:
            hopital = appareil.hopital
            Appareil.objects.filter(pk=appareil.pk).update(
                derniere_connexion=timezone.now(), derniere_ip=request.META.get("REMOTE_ADDR"))
        else:
            hopital = hopital_par_cle(cle)
        if hopital is None:
            return JsonResponse({"erreur": "clé API invalide"}, status=401)
        request.hopital = hopital
        request.appareil = appareil
        return vue(request, *args, **kwargs)

    return enveloppe


def lire_json(request):
    try:
        return json.loads(request.body or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None


def entier(valeur):
    if valeur in (None, ""):
        return None
    return int(round(float(valeur)))


def fiche_json(patient):
    m = patient.derniere_mesure()
    # Chaque capteur peut manquer une mesure (sonde froide, etc.) : on affiche
    # la dernière valeur VALIDE de chaque grandeur, pas seulement la dernière ligne.
    m_temp = patient.mesures.filter(temperature__isnull=False).first()
    m_tension = patient.mesures.filter(systolique__isnull=False).first()
    prochain = patient.rendez_vous.filter(date_heure__gte=timezone.now()).select_related("docteur").first()
    return {
        "patient_id": patient.code,
        "prenom": patient.prenom,
        "nom": patient.nom,
        "age": patient.age,
        "sexe": patient.get_sexe_display(),
        "taille_cm": patient.taille_cm,
        "poids_kg": float(patient.poids_kg),
        "imc": patient.imc,
        "categorie_imc": patient.categorie_imc,
        "groupe_sanguin": patient.groupe_complet,
        "allergies": patient.allergies or "Aucune connue",
        "chambre": patient.chambre,
        "medecin": str(patient.medecin) if patient.medecin else None,
        "derniere_mesure": None
        if m is None
        else {
            "horodatage": m.horodatage.isoformat(),
            "systolique": m_tension.systolique if m_tension else None,
            "diastolique": m_tension.diastolique if m_tension else None,
            "pouls": m.pouls,
            "spo2": m.spo2,
            "temperature": float(m_temp.temperature) if m_temp else None,
            "poids_kg": float(m.poids_kg) if m.poids_kg is not None else None,
            "taille_cm": m.taille_cm,
            "source": m.get_source_display(),
            "niveau": m.niveau,
        },
        "prochain_rendez_vous": None
        if prochain is None
        else {
            "date_heure": prochain.date_heure.isoformat(),
            "docteur": str(prochain.docteur),
            "motif": prochain.motif,
        },
        "alertes_actives": patient.alertes.filter(acquittee=False).count(),
        "url": f"/patients/{patient.code}/",
    }


# ---------------------------------------------------------------- API Node-RED

@csrf_exempt
@require_POST
@cle_api_requise
def api_mesure(request):
    """
    Reçoit une mesure depuis Node-RED. Le patient est désigné par son
    Patient_ID ou par l'UID de sa carte RFID (cas de la station de triage) :
    { "uid": "9A3F12C4", "poids_kg": 72.4, "taille_cm": 176,
      "temperature": 36.8, "source": "station" }
    { "patient_id": "P0042", "systolique": 128, "diastolique": 82, "pouls": 74, "spo2": 98 }
    """
    data = lire_json(request)
    if data is None:
        return JsonResponse({"erreur": "JSON invalide"}, status=400)
    patient = None
    if data.get("uid"):
        carte = CarteRFID.objects.select_related("patient").filter(
            uid=normaliser_uid(data["uid"]), active=True, patient__hopital=request.hopital
        ).first()
        patient = carte.patient if carte else None
    elif data.get("patient_id"):
        patient = Patient.objects.filter(hopital=request.hopital, code=data["patient_id"]).first()
    if patient is None:
        return JsonResponse({"erreur": "patient inconnu"}, status=404)
    return enregistrer_mesure(patient, data)


def enregistrer_mesure(patient, data, saisie_par=None):
    """
    Valide et enregistre une mesure pour un patient (API des capteurs, Node-RED, saisie manuelle).
    Une mesure d'appareil arrive « à valider » ; une saisie du personnel est validée par son auteur.
    """
    try:
        valeurs = {
            "systolique": entier(data.get("systolique")),
            "diastolique": entier(data.get("diastolique")),
            "pouls": entier(data.get("pouls")),
            "spo2": entier(data.get("spo2")),
        }
        temp = data.get("temperature")
        valeurs["temperature"] = Decimal(str(round(float(temp), 1))) if temp not in (None, "") else None
        poids = data.get("poids_kg")
        poids = Decimal(str(round(float(poids), 1))) if poids not in (None, "") else None
        taille = entier(data.get("taille_cm"))
    except (TypeError, ValueError, InvalidOperation):
        return JsonResponse({"erreur": "valeur non numérique"}, status=400)

    # Bornes de vraisemblance : une valeur hors bornes vient d'un capteur mal
    # calibré ou mal placé, on la refuse plutôt que de fausser le dossier.
    if poids is not None and not (Decimal("2") <= poids <= Decimal("300")):
        return JsonResponse({"erreur": f"poids invraisemblable : {poids} kg"}, status=400)
    if taille is not None and not (40 <= taille <= 250):
        return JsonResponse({"erreur": f"taille invraisemblable : {taille} cm"}, status=400)
    if valeurs["temperature"] is not None and not (Decimal("25") <= valeurs["temperature"] <= Decimal("45")):
        return JsonResponse({"erreur": f"température invraisemblable : {valeurs['temperature']} °C"}, status=400)

    bornes = {"systolique": (50, 260), "diastolique": (30, 160), "pouls": (30, 220), "spo2": (50, 100)}
    for champ, (mini, maxi) in bornes.items():
        if valeurs[champ] is not None and not (mini <= valeurs[champ] <= maxi):
            return JsonResponse({"erreur": f"{champ} invraisemblable : {valeurs[champ]}"}, status=400)
    if valeurs["systolique"] is not None and valeurs["diastolique"] is not None \
            and valeurs["systolique"] <= valeurs["diastolique"]:
        return JsonResponse({"erreur": "la systolique doit être supérieure à la diastolique"}, status=400)

    if all(v is None for v in valeurs.values()) and poids is None and taille is None:
        return JsonResponse({"erreur": "aucune valeur"}, status=400)

    anomalies = evaluer(**valeurs)
    source = data.get("source", "station")
    if source not in dict(Mesure.SOURCES):
        source = "station"
    if source in ("ds18b20", "station"):
        # Une sonde DS18B20 mesure la peau (aisselle ≈ 0,5 °C sous la température
        # centrale, doigts bien plus bas) : une valeur basse signifie souvent une
        # sonde mal placée, pas une hypothermie. On ne génère donc pas cette alerte.
        anomalies = [a for a in anomalies if not a[2].startswith("Hypothermie")]
    mesure = Mesure.objects.create(
        patient=patient, source=source, niveau=niveau_global(anomalies),
        poids_kg=poids, taille_cm=taille, **valeurs,
        validee=bool(saisie_par), validee_par=saisie_par or "",
        validee_le=timezone.now() if saisie_par else None,
    )

    # Le poids et la taille mesurés mettent à jour la fiche (et donc l'IMC).
    champs = []
    if poids is not None:
        patient.poids_kg = poids
        champs.append("poids_kg")
    if taille is not None:
        patient.taille_cm = taille
        champs.append("taille_cm")
    if champs:
        patient.save(update_fields=champs)

    nouvelles = []
    for type_, niveau, message in anomalies:
        recente = patient.alertes.filter(
            type=type_, acquittee=False, horodatage__gte=timezone.now() - DELAI_ANTI_REPETITION
        ).first()
        # On crée une alerte si aucune n'est ouverte, ou si la situation s'aggrave.
        if recente is None or (recente.niveau == "attention" and niveau == "critique"):
            Alerte.objects.create(patient=patient, mesure=mesure, type=type_, niveau=niveau, message=message)
            nouvelles.append({"type": type_, "niveau": niveau, "message": message})

    return JsonResponse(
        {"ok": True, "patient_id": patient.code, "mesure_id": mesure.id, "niveau": mesure.niveau,
         "imc": patient.imc, "poids_kg": float(patient.poids_kg), "taille_cm": patient.taille_cm,
         "nouvelles_alertes": nouvelles},
        status=201,
    )


@csrf_exempt
@require_POST
@cle_api_requise
def api_scan(request):
    """
    Reçoit le résultat du flux RFID de Node-RED.
    Carte reconnue : { "uid": "...", "trouve": true, "patient": {...ligne SQL...} }
    Carte refusée : { "uid": "...", "trouve": false }
    """
    data = lire_json(request)
    if data is None or not data.get("uid"):
        return JsonResponse({"erreur": "uid manquant"}, status=400)
    uid = normaliser_uid(data["uid"])

    # Django revérifie la carte : Node-RED ne peut pas imposer un patient.
    # Une carte d'un AUTRE hôpital est refusée comme une carte inconnue.
    carte = CarteRFID.objects.select_related("patient").filter(
        uid=uid, active=True, patient__hopital=request.hopital
    ).first()
    patient = carte.patient if carte else None
    Passage.objects.create(hopital=request.hopital, uid=uid, patient=patient, accepte=patient is not None)

    if patient is None:
        return JsonResponse({"ok": True, "accepte": False, "uid": uid})
    return JsonResponse({"ok": True, "accepte": True, "uid": uid, "fiche": fiche_json(patient)})


@require_GET
@personnel_requis
def api_dernier_passage(request):
    """Interrogée toutes les 2 s par la page Accueil."""
    passage = Passage.objects.filter(hopital=request.hopital).select_related("patient").first()
    if passage is None:
        return JsonResponse({"passage": None})
    reponse = {
        "id": passage.id,
        "uid": passage.uid,
        "accepte": passage.accepte,
        "horodatage": passage.horodatage.isoformat(),
    }
    if passage.patient:
        reponse["fiche"] = fiche_json(passage.patient)
        # une seule ligne par badge et par personne qui regarde l'accueil
        journaliser_acces(request, passage.patient, "accueil", f"badge n° {passage.id}", dedoublonner_s=600)
    return JsonResponse({"passage": reponse})


@require_GET
@personnel_requis
def api_patient(request, code):
    patient = get_object_or_404(Patient, hopital=request.hopital, code=code)
    journaliser_acces(request, patient, "api")
    return JsonResponse(fiche_json(patient))


@require_GET
@personnel_requis
def api_historique(request, code):
    patient = get_object_or_404(Patient, hopital=request.hopital, code=code)
    heures = min(int(request.GET.get("heures", 6)), 72)
    depuis = timezone.now() - timedelta(hours=heures)
    mesures = patient.mesures.filter(horodatage__gte=depuis).order_by("horodatage")[:2000]
    return JsonResponse(
        {
            "patient_id": code,
            "mesures": [
                {
                    "t": m.horodatage.isoformat(),
                    "systolique": m.systolique,
                    "diastolique": m.diastolique,
                    "pouls": m.pouls,
                    "spo2": m.spo2,
                    "temperature": float(m.temperature) if m.temperature is not None else None,
                    "poids_kg": float(m.poids_kg) if m.poids_kg is not None else None,
                    "taille_cm": m.taille_cm,
                    "source": m.source,
                }
                for m in mesures
            ],
        }
    )


# ---------------------------------------------------------------- pages

@personnel_requis
def tableau_de_bord(request):
    derniere = Mesure.objects.filter(patient=OuterRef("pk")).order_by("-horodatage")
    h = request.hopital
    patients = (
        Patient.objects.filter(hopital=h).annotate(
            sys=Subquery(derniere.filter(systolique__isnull=False).values("systolique")[:1]),
            dia=Subquery(derniere.filter(systolique__isnull=False).values("diastolique")[:1]),
            pouls=Subquery(derniere.values("pouls")[:1]),
            spo2=Subquery(derniere.values("spo2")[:1]),
            temp=Subquery(derniere.filter(temperature__isnull=False).values("temperature")[:1]),
            niveau=Subquery(derniere.values("niveau")[:1]),
            maj=Subquery(derniere.values("horodatage")[:1]),
            nb_alertes=Count("alertes", filter=Q(alertes__acquittee=False), distinct=True),
            nb_a_valider=Count("mesures", filter=Q(mesures__validee=False), distinct=True),
        )
    )
    filtre = request.GET.get("filtre", "")
    if filtre in ("critique", "attention"):
        patients = patients.filter(niveau=filtre)
    elif filtre == "a_valider":
        patients = patients.filter(nb_a_valider__gt=0)
    recherche = request.GET.get("q", "").strip()
    if recherche:
        patients = patients.filter(
            Q(code__icontains=recherche) | Q(nom__icontains=recherche) | Q(prenom__icontains=recherche)
        )

    # Ordre : alertes critiques, puis « attention », puis les patients mesurés
    # le plus récemment par la station, puis les autres.
    patients = sorted(
        patients,
        key=lambda p: (
            {"critique": 0, "attention": 1}.get(p.niveau, 2),
            -(p.maj.timestamp() if p.maj else 0),
            p.code,
        ),
    )
    il_y_a_1h = timezone.now() - timedelta(hours=1)
    stats = {
        "patients": Patient.objects.filter(hopital=h).count(),
        "critiques": Alerte.objects.filter(patient__hopital=h, acquittee=False, niveau="critique").count(),
        "attention": Alerte.objects.filter(patient__hopital=h, acquittee=False, niveau="attention").count(),
        "mesures_1h": Mesure.objects.filter(patient__hopital=h, horodatage__gte=il_y_a_1h).count(),
        "a_valider": Mesure.objects.filter(patient__hopital=h, validee=False).count(),
    }
    params = request.GET.copy()
    params["auto"] = "1"
    return render(
        request,
        "clinique/tableau_de_bord.html",
        {"patients": patients, "stats": stats, "filtre": filtre, "q": recherche, "url_auto": params.urlencode()},
    )


@personnel_requis
def fiche_patient(request, code):
    patient = get_object_or_404(Patient.objects.select_related("medecin", "utilisateur"),
                                hopital=request.hopital, code=code)
    journaliser_acces(request, patient, "fiche")
    recentes = list(patient.mesures.filter(horodatage__gte=timezone.now() - timedelta(hours=2)))
    return render(
        request,
        "clinique/fiche_patient.html",
        {
            "patient": patient,
            "mesure": patient.derniere_mesure(),
            "tendance_sys": tendance(recentes, "systolique"),
            "tendance_temp": tendance(recentes, "temperature"),
            "rendez_vous": patient.rendez_vous.filter(date_heure__gte=timezone.now()).select_related("docteur")[:5],
            "form_rdv": FormulaireRendezVous(request.hopital),
            "nb_a_valider": patient.mesures.filter(validee=False).count(),
            "acces": patient.acces.all()[:10] if est_admin(request.user) else None,
            "consultations": patient.consultations.select_related("docteur", "paiement")[:5],
            "alertes": patient.alertes.all()[:10],
            "dernieres_mesures": patient.mesures.all()[:15],
            "cartes": patient.cartes.all(),
        },
    )


@personnel_requis
def accueil(request):
    return render(request, "clinique/accueil.html")


@personnel_requis
def liste_alertes(request):
    alertes = Alerte.objects.filter(patient__hopital=request.hopital).select_related("patient")
    if request.GET.get("toutes") != "1":
        alertes = alertes.filter(acquittee=False)
    return render(
        request,
        "clinique/alertes.html",
        {"alertes": alertes[:200], "toutes": request.GET.get("toutes") == "1"},
    )


@require_POST
@personnel_requis
def acquitter_alerte(request, pk):
    alerte = get_object_or_404(Alerte, pk=pk, patient__hopital=request.hopital)
    alerte.acquittee = True
    alerte.save(update_fields=["acquittee"])
    messages.success(request, f"Alerte acquittée : {alerte.message} ({alerte.patient.code}).")
    return redirect(request.POST.get("suivant") or "alertes")


@personnel_requis
def journal_passages(request):
    return render(
        request,
        "clinique/passages.html",
        {"passages": Passage.objects.filter(hopital=request.hopital).select_related("patient")[:100]},
    )
