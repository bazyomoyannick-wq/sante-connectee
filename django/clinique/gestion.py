"""
Pages de gestion pour le personnel de l'hôpital (sans passer par /admin/) :
nouveau patient, carte RFID, accès « Mon dossier », rendez-vous, validation des
mesures, journal des consultations (administrateur).
Chaque action est limitée à l'hôpital du compte et inscrite dans le journal des accès.
"""
import re
import unicodedata
from collections import OrderedDict
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.models import User
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from .formulaires import FormulaireCarte, FormulaireNouveauPatient, FormulaireRendezVous
from .management.commands.creer_compte_patient import mot_de_passe_lisible
from .models import AccesDossier, CarteRFID, Mesure, Patient, Profil, RendezVous
from .personnel import admin_requis, personnel_requis
from .securite import journaliser_acces


def patient_de(request, code):
    return get_object_or_404(Patient, hopital=request.hopital, code=code)


# ---------------------------------------------------------------- patients

@personnel_requis
def nouveau_patient(request):
    form = FormulaireNouveauPatient(request.hopital, request.POST or None)
    if request.method == "POST" and form.is_valid():
        patient = form.save()
        journaliser_acces(request, patient, "modification", "dossier créé", dedoublonner_s=0)
        texte = f"Patient {patient.code} – {patient.nom_complet} créé."
        if form.cleaned_data.get("uid_carte"):
            texte += f" Carte {form.cleaned_data['uid_carte']} associée."
        messages.success(request, texte)
        return redirect("fiche_patient", code=patient.code)
    return render(request, "clinique/nouveau_patient.html", {"form": form})


@require_POST
@personnel_requis
def ajouter_carte(request, code):
    patient = patient_de(request, code)
    form = FormulaireCarte(request.POST)
    if form.is_valid():
        CarteRFID.objects.create(uid=form.cleaned_data["uid"], patient=patient)
        journaliser_acces(request, patient, "modification", f"carte {form.cleaned_data['uid']} ajoutée", 0)
        messages.success(request, f"Carte {form.cleaned_data['uid']} associée à {patient.nom_complet}.")
    else:
        messages.error(request, form.errors["uid"][0])
    return redirect("fiche_patient", code=code)


def identifiant_libre(patient):
    base = unicodedata.normalize("NFKD", f"{patient.prenom}.{patient.nom}").encode("ascii", "ignore").decode()
    base = re.sub(r"[^a-z0-9.]", "", base.lower()) or patient.code.lower()
    identifiant, n = base, 1
    while User.objects.filter(username=identifiant).exists():
        n += 1
        identifiant = f"{base}{n}"
    return identifiant


@require_POST
@personnel_requis
def acces_mon_dossier(request, code):
    """Crée le compte « Mon dossier » du patient, ou réinitialise son mot de passe."""
    patient = patient_de(request, code)
    mdp = mot_de_passe_lisible()
    user = patient.utilisateur
    if user is None:
        user = User(username=identifiant_libre(patient), first_name=patient.prenom, last_name=patient.nom)
        user.set_password(mdp)
        user.save()
        Profil.objects.create(utilisateur=user, hopital=request.hopital, role="patient")
        patient.utilisateur = user
        patient.save(update_fields=["utilisateur"])
        action = "créé"
    else:
        user.set_password(mdp)
        user.is_active = True
        user.save()
        action = "mot de passe réinitialisé"
    journaliser_acces(request, patient, "modification", f"accès Mon dossier {action}", 0)
    adresse = request.build_absolute_uri(f"/mon-dossier/connexion/?h={request.hopital.code}")
    messages.success(request, f"Accès Mon dossier {action}. À remettre au patient (affiché une seule fois) : "
                              f"identifiant « {user.username} », mot de passe « {mdp} », adresse {adresse}")
    return redirect("fiche_patient", code=code)


# ---------------------------------------------------------------- rendez-vous

@require_POST
@personnel_requis
def nouveau_rendez_vous(request, code):
    patient = patient_de(request, code)
    form = FormulaireRendezVous(request.hopital, request.POST)
    if form.is_valid():
        rdv = form.save(commit=False)
        rdv.patient = patient
        rdv.save()
        quand = timezone.localtime(rdv.date_heure)
        journaliser_acces(request, patient, "modification", f"rendez-vous du {quand:%Y-%m-%d %H:%M}", 0)
        messages.success(request, f"Rendez-vous réservé le {quand:%d/%m/%Y à %H h %M} avec {rdv.docteur}.")
    else:
        erreurs = [e for liste in form.errors.values() for e in liste]
        messages.error(request, "Rendez-vous refusé : " + " ".join(erreurs))
    return redirect(f"/patients/{code}/#rendez-vous")


@require_POST
@personnel_requis
def annuler_rendez_vous(request, pk):
    rdv = get_object_or_404(RendezVous.objects.select_related("patient", "docteur"),
                            pk=pk, patient__hopital=request.hopital)
    patient, quand = rdv.patient, timezone.localtime(rdv.date_heure)
    rdv.delete()          # inscrit dans l'historique des suppressions
    journaliser_acces(request, patient, "modification", f"rendez-vous du {quand:%Y-%m-%d %H:%M} annulé", 0)
    messages.success(request, f"Rendez-vous du {quand:%d/%m/%Y à %H h %M} annulé.")
    return redirect(request.POST.get("suivant") or f"/patients/{patient.code}/#rendez-vous")


@personnel_requis
def agenda(request):
    """Rendez-vous à venir de l'hôpital (30 jours), regroupés par jour."""
    debut = timezone.now()
    rdvs = (RendezVous.objects.filter(patient__hopital=request.hopital, date_heure__gte=debut,
                                      date_heure__lt=debut + timedelta(days=30))
            .select_related("patient", "docteur").order_by("date_heure"))
    jours = OrderedDict()
    for r in rdvs:
        jours.setdefault(timezone.localtime(r.date_heure).date(), []).append(r)
    return render(request, "clinique/agenda.html", {"jours": jours})


# ---------------------------------------------------------------- validation des mesures

@require_POST
@personnel_requis
def valider_mesures(request, code):
    """Valide une mesure (champ « mesure ») ou toutes les mesures en attente du patient."""
    patient = patient_de(request, code)
    a_valider = patient.mesures.filter(validee=False)
    if request.POST.get("mesure"):
        a_valider = a_valider.filter(pk=request.POST["mesure"])
    nb = a_valider.update(validee=True, validee_par=request.user.get_username(), validee_le=timezone.now())
    if nb:
        journaliser_acces(request, patient, "modification", f"{nb} mesure(s) validée(s)", 0)
        messages.success(request, f"{nb} mesure(s) validée(s).")
    return redirect(f"/patients/{code}/#mesures")


# ---------------------------------------------------------------- journal des consultations

@admin_requis
def journal_acces(request):
    acces = AccesDossier.objects.filter(hopital=request.hopital)
    patient = request.GET.get("patient", "").strip().upper()
    utilisateur = request.GET.get("utilisateur", "").strip()
    if patient:
        acces = acces.filter(patient_code=patient)
    if utilisateur:
        acces = acces.filter(utilisateur__iexact=utilisateur)
    return render(request, "clinique/journal_acces.html",
                  {"acces": acces[:300], "patient": patient, "utilisateur": utilisateur})
