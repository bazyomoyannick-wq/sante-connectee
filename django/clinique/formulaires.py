"""Formulaires des pages du personnel : nouveau patient, carte RFID, rendez-vous."""
import re
from datetime import date, timedelta

from django import forms
from django.utils import timezone

from .models import CarteRFID, Docteur, Patient, RendezVous, normaliser_uid

ECART_RDV = timedelta(minutes=30)     # deux rendez-vous d'un même médecin : 30 min d'écart minimum


def verifier_uid(uid):
    uid = normaliser_uid(uid)
    if len(uid) < 8:
        raise forms.ValidationError("UID invalide : 8 caractères hexadécimaux minimum (ex. FA8523BE).")
    if CarteRFID.objects.filter(uid=uid).exists():
        raise forms.ValidationError(f"La carte {uid} est déjà attribuée à un patient.")
    return uid


def prochain_code(hopital):
    """P0001, P0002… : numéro suivant dans CET hôpital."""
    numeros = [int(c[1:]) for c in hopital.patients.values_list("code", flat=True) if re.fullmatch(r"P\d+", c)]
    return f"P{(max(numeros, default=0) + 1):04d}"


class FormulaireNouveauPatient(forms.ModelForm):
    uid_carte = forms.CharField(label="Carte RFID (UID, facultatif)", required=False, max_length=32,
                                help_text="Badgez la carte : son UID s'affiche dans le Journal RFID.")

    class Meta:
        model = Patient
        fields = ["prenom", "nom", "date_naissance", "sexe", "taille_cm", "poids_kg",
                  "groupe_sanguin", "rhesus", "allergies", "chambre", "medecin"]
        labels = {"prenom": "Prénom", "date_naissance": "Date de naissance", "taille_cm": "Taille (cm)",
                  "poids_kg": "Poids (kg)", "groupe_sanguin": "Groupe sanguin", "rhesus": "Rhésus",
                  "chambre": "Chambre", "medecin": "Médecin traitant"}
        widgets = {
            "date_naissance": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "taille_cm": forms.NumberInput(attrs={"min": 40, "max": 250}),
            "poids_kg": forms.NumberInput(attrs={"min": 2, "max": 300, "step": "0.1"}),
        }

    def __init__(self, hopital, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hopital = hopital
        self.fields["medecin"].queryset = Docteur.objects.filter(hopital=hopital)

    def clean_date_naissance(self):
        d = self.cleaned_data["date_naissance"]
        if d > date.today():
            raise forms.ValidationError("La date de naissance est dans le futur.")
        if d.year < date.today().year - 120:
            raise forms.ValidationError("Date de naissance invraisemblable.")
        return d

    def clean_taille_cm(self):
        t = self.cleaned_data["taille_cm"]
        if not 40 <= t <= 250:
            raise forms.ValidationError("Taille entre 40 et 250 cm.")
        return t

    def clean_poids_kg(self):
        p = self.cleaned_data["poids_kg"]
        if not 2 <= p <= 300:
            raise forms.ValidationError("Poids entre 2 et 300 kg.")
        return p

    def clean_uid_carte(self):
        uid = self.cleaned_data.get("uid_carte", "").strip()
        return verifier_uid(uid) if uid else ""

    def save(self, commit=True):
        patient = super().save(commit=False)
        patient.hopital = self.hopital
        patient.code = prochain_code(self.hopital)
        patient.save()
        if self.cleaned_data.get("uid_carte"):
            CarteRFID.objects.create(uid=self.cleaned_data["uid_carte"], patient=patient)
        return patient


class FormulaireCarte(forms.Form):
    uid = forms.CharField(max_length=32)

    def clean_uid(self):
        return verifier_uid(self.cleaned_data["uid"])


class FormulaireRendezVous(forms.ModelForm):
    class Meta:
        model = RendezVous
        fields = ["docteur", "date_heure", "motif"]
        labels = {"docteur": "Médecin", "date_heure": "Date et heure", "motif": "Motif"}
        widgets = {"date_heure": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")}

    def __init__(self, hopital, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["docteur"].queryset = Docteur.objects.filter(hopital=hopital)
        self.fields["date_heure"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"]

    def clean(self):
        donnees = super().clean()
        quand, docteur = donnees.get("date_heure"), donnees.get("docteur")
        if quand and quand <= timezone.now():
            self.add_error("date_heure", "Le rendez-vous doit être dans le futur.")
        if quand and docteur:
            conflit = RendezVous.objects.filter(docteur=docteur, date_heure__gt=quand - ECART_RDV,
                                                date_heure__lt=quand + ECART_RDV).first()
            if conflit:
                heure = timezone.localtime(conflit.date_heure).strftime("%H h %M")
                self.add_error("date_heure", f"{docteur} a déjà un rendez-vous à {heure} ce jour-là.")
        return donnees
