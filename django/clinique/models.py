"""
Modèles de la clinique.

Les noms de tables (db_table) sont fixés pour que Node-RED puisse les
interroger directement en SQL (nœuds « Check CARD » et « SELECT Patient »).
"""
import secrets
from datetime import date, timedelta

from django.conf import settings
from django.core.validators import FileExtensionValidator, RegexValidator
from django.db import models
from django.utils import timezone


def generer_cle_api():
    """Clé API d'un hôpital : 32 caractères aléatoires (à copier dans ses ESP32)."""
    return secrets.token_urlsafe(24)


class Hopital(models.Model):
    """
    Un établissement qui utilise la plateforme. Toutes les données (patients,
    docteurs, passages RFID, comptes) appartiennent à un hôpital, et un compte
    ne voit jamais les données d'un autre hôpital.
    """

    nom = models.CharField(max_length=100)
    code = models.SlugField("code court", max_length=30, unique=True,
                            help_text="ex. chu-nord : utilisé dans l'adresse de connexion (?h=chu-nord)")
    couleur = models.CharField(
        "couleur principale", max_length=7, default="#0f5c63",
        validators=[RegexValidator(r"^#[0-9a-fA-F]{6}$", "Format attendu : #RRGGBB (ex. #0f5c63).")],
    )
    logo = models.FileField(
        upload_to="logos/", blank=True,
        validators=[FileExtensionValidator(["png", "jpg", "jpeg", "webp"])],
    )
    # Les ESP32 d'un hôpital envoient SA clé : c'est elle qui désigne l'hôpital.
    cle_api = models.CharField("clé API des capteurs", max_length=64, unique=True, default=generer_cle_api)

    class Meta:
        db_table = "hopitaux"
        ordering = ["nom"]
        verbose_name = "hôpital"
        verbose_name_plural = "mon hôpital"

    def __str__(self):
        return self.nom


class Profil(models.Model):
    """Rattache chaque compte à UN hôpital, avec son rôle."""

    ROLES = [("admin", "Administrateur"), ("utilisateur", "Utilisateur"), ("patient", "Patient")]

    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, related_name="profil", on_delete=models.CASCADE)
    hopital = models.ForeignKey(Hopital, related_name="profils", on_delete=models.CASCADE)
    role = models.CharField("rôle", max_length=12, choices=ROLES, default="utilisateur")

    class Meta:
        db_table = "profils"
        verbose_name = "rôle"
        verbose_name_plural = "rôle"

    def __str__(self):
        return f"{self.utilisateur} – {self.get_role_display()} ({self.hopital.code})"

    @property
    def est_personnel(self):
        return self.role in ("admin", "utilisateur")


class Docteur(models.Model):
    hopital = models.ForeignKey(Hopital, related_name="docteurs", on_delete=models.CASCADE)
    prenom = models.CharField(max_length=60)
    nom = models.CharField(max_length=60)
    specialite = models.CharField(max_length=80, default="Médecine générale")
    courriel = models.EmailField(blank=True)

    class Meta:
        db_table = "docteurs"
        ordering = ["nom", "prenom"]

    def __str__(self):
        return f"Dr {self.prenom} {self.nom}"


class Patient(models.Model):
    SEXES = [("F", "Femme"), ("M", "Homme"), ("X", "Autre")]
    GROUPES = [(g, g) for g in ("A", "B", "AB", "O")]
    RHESUS = [("+", "Positif"), ("-", "Négatif")]

    hopital = models.ForeignKey(Hopital, related_name="patients", on_delete=models.CASCADE)
    code = models.CharField("Patient_ID", max_length=10)
    prenom = models.CharField(max_length=60)
    nom = models.CharField(max_length=60)
    date_naissance = models.DateField()
    sexe = models.CharField(max_length=1, choices=SEXES)
    taille_cm = models.PositiveSmallIntegerField()
    poids_kg = models.DecimalField(max_digits=5, decimal_places=1)
    groupe_sanguin = models.CharField(max_length=2, choices=GROUPES)
    rhesus = models.CharField(max_length=1, choices=RHESUS)
    allergies = models.CharField(max_length=200, blank=True)
    chambre = models.CharField("localisation", max_length=20, blank=True)
    medecin = models.ForeignKey(Docteur, null=True, blank=True, on_delete=models.SET_NULL)
    # Compte de connexion à l'application mobile « Mon dossier » (facultatif)
    utilisateur = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="patient", verbose_name="compte de l'application mobile",
    )

    class Meta:
        db_table = "patients"
        ordering = ["code"]
        # Chaque hôpital numérote ses patients : P0001 peut exister dans deux hôpitaux.
        constraints = [models.UniqueConstraint(fields=["hopital", "code"], name="patient_code_unique_par_hopital")]

    def __str__(self):
        return f"{self.code} – {self.prenom} {self.nom}"

    @property
    def nom_complet(self):
        return f"{self.prenom} {self.nom}"

    @property
    def age(self):
        auj = date.today()
        n = self.date_naissance
        return auj.year - n.year - ((auj.month, auj.day) < (n.month, n.day))

    @property
    def imc(self):
        # Taille ou poids absent (0) : IMC impossible à calculer, pas d'erreur
        if not self.taille_cm or not self.poids_kg:
            return None
        taille_m = self.taille_cm / 100
        return round(float(self.poids_kg) / (taille_m * taille_m), 1)

    @property
    def categorie_imc(self):
        imc = self.imc
        if imc is None:
            return "Taille ou poids manquant"
        if imc < 16:
            return "Maigreur sévère"
        if imc < 18.5:
            return "Insuffisance pondérale"
        if imc < 25:
            return "Poids normal"
        if imc < 30:
            return "Surpoids"
        if imc < 40:
            return "Obésité"
        return "Obésité morbide"

    @property
    def groupe_complet(self):
        return f"{self.groupe_sanguin}{self.rhesus}"

    def derniere_mesure(self):
        return self.mesures.order_by("-horodatage").first()


class CarteRFID(models.Model):
    uid = models.CharField("UID de la carte", max_length=32, unique=True)
    patient = models.ForeignKey(Patient, related_name="cartes", on_delete=models.CASCADE)
    active = models.BooleanField(default=True)
    date_emission = models.DateField(default=date.today)

    class Meta:
        db_table = "cartes_rfid"
        verbose_name = "carte RFID"
        verbose_name_plural = "cartes RFID"

    def save(self, *args, **kwargs):
        # Format normalisé : majuscules, sans séparateurs (ex. « 9A3F12C4 »).
        self.uid = normaliser_uid(self.uid)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.uid} → {self.patient.code}"


def normaliser_uid(uid):
    return "".join(c for c in str(uid).upper() if c in "0123456789ABCDEF")


class RendezVous(models.Model):
    patient = models.ForeignKey(Patient, related_name="rendez_vous", on_delete=models.CASCADE)
    docteur = models.ForeignKey(Docteur, on_delete=models.PROTECT)
    date_heure = models.DateTimeField()
    motif = models.CharField(max_length=120)

    class Meta:
        db_table = "rendez_vous"
        ordering = ["date_heure"]
        verbose_name = "rendez-vous"
        verbose_name_plural = "rendez-vous"


class Consultation(models.Model):
    patient = models.ForeignKey(Patient, related_name="consultations", on_delete=models.CASCADE)
    docteur = models.ForeignKey(Docteur, on_delete=models.PROTECT)
    date = models.DateTimeField(default=timezone.now)
    diagnostic = models.CharField(max_length=200)
    notes = models.TextField(blank=True)

    class Meta:
        db_table = "consultations"
        ordering = ["-date"]


class Paiement(models.Model):
    MODES = [("carte", "Carte"), ("comptant", "Comptant"), ("assurance", "Assurance")]
    consultation = models.OneToOneField(Consultation, related_name="paiement", on_delete=models.CASCADE)
    montant = models.DecimalField(max_digits=8, decimal_places=2)
    mode = models.CharField(max_length=10, choices=MODES)
    date = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "paiements"


class Mesure(models.Model):
    SOURCES = [
        ("station", "Station de triage ESP32"),
        ("ds18b20", "Capteur DS18B20"),
        ("simulation", "Simulation MQTT"),
        ("manuel", "Saisie"),
    ]

    patient = models.ForeignKey(Patient, related_name="mesures", on_delete=models.CASCADE)
    horodatage = models.DateTimeField(default=timezone.now, db_index=True)
    systolique = models.PositiveSmallIntegerField(null=True, blank=True)
    diastolique = models.PositiveSmallIntegerField(null=True, blank=True)
    pouls = models.PositiveSmallIntegerField(null=True, blank=True)
    spo2 = models.PositiveSmallIntegerField("SpO₂ (%)", null=True, blank=True)
    temperature = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    poids_kg = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    taille_cm = models.PositiveSmallIntegerField(null=True, blank=True)
    source = models.CharField(max_length=12, choices=SOURCES, default="station")
    niveau = models.CharField(max_length=10, default="normal")
    # Une mesure d'appareil est « à valider » : l'infirmière la confirme avant qu'elle fasse foi.
    validee = models.BooleanField("validée", default=False)
    validee_par = models.CharField("validée par", max_length=150, blank=True)
    validee_le = models.DateTimeField("validée le", null=True, blank=True)

    class Meta:
        db_table = "mesures"
        ordering = ["-horodatage"]
        indexes = [models.Index(fields=["patient", "-horodatage"])]

    def __str__(self):
        valeurs = []
        if self.systolique is not None:
            valeurs.append(f"{self.systolique}/{self.diastolique} mmHg")
        if self.temperature is not None:
            valeurs.append(f"{self.temperature} °C")
        if self.poids_kg is not None:
            valeurs.append(f"{self.poids_kg} kg")
        if self.taille_cm is not None:
            valeurs.append(f"{self.taille_cm} cm")
        return f"Mesure {self.patient.code} du {timezone.localtime(self.horodatage):%Y-%m-%d %H:%M} : " + ", ".join(valeurs)


class Alerte(models.Model):
    NIVEAUX = [("attention", "Attention"), ("critique", "Critique")]

    patient = models.ForeignKey(Patient, related_name="alertes", on_delete=models.CASCADE)
    mesure = models.ForeignKey(Mesure, null=True, on_delete=models.SET_NULL)
    horodatage = models.DateTimeField(default=timezone.now)
    type = models.CharField(max_length=30)
    niveau = models.CharField(max_length=10, choices=NIVEAUX)
    message = models.CharField(max_length=200)
    acquittee = models.BooleanField(default=False)

    class Meta:
        db_table = "alertes"
        ordering = ["-horodatage"]

    def __str__(self):
        return f"Alerte {self.patient.code} : {self.message}"


class Passage(models.Model):
    """Journal des cartes présentées au lecteur de l'accueil."""

    hopital = models.ForeignKey(Hopital, related_name="passages", on_delete=models.CASCADE)
    uid = models.CharField(max_length=32)
    patient = models.ForeignKey(Patient, null=True, blank=True, on_delete=models.SET_NULL)
    accepte = models.BooleanField()
    horodatage = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = "passages"
        ordering = ["-horodatage"]


class Suppression(models.Model):
    """Historique des suppressions : qui a supprimé quoi, quand, et ce que contenait l'objet."""

    hopital = models.ForeignKey(Hopital, null=True, related_name="suppressions", on_delete=models.CASCADE)
    horodatage = models.DateTimeField(default=timezone.now)
    utilisateur = models.CharField(max_length=150, blank=True)   # gardé même si le compte est supprimé
    type_objet = models.CharField(max_length=40)
    identifiant = models.CharField(max_length=40)
    description = models.CharField(max_length=250)
    donnees = models.JSONField(default=dict)

    class Meta:
        db_table = "suppressions"
        ordering = ["-horodatage"]
        verbose_name = "suppression"

    def __str__(self):
        return f"{self.horodatage:%Y-%m-%d %H:%M} – {self.type_objet} {self.identifiant} par {self.utilisateur or '?'}"


ALPHABET_CODE = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"   # sans 0/O, 1/I/L : facile à taper


def generer_code_activation():
    return "".join(secrets.choice(ALPHABET_CODE) for _ in range(8))


class Appareil(models.Model):
    """
    Un équipement (ESP32) acheté par un hôpital.

    1. L'administrateur l'ajoute dans /admin/ : un CODE D'ACTIVATION est créé.
    2. Sur le portail Wi-Fi de l'ESP32, on tape ce code : l'ESP32 appelle
       POST /api/appareils/activer/ et reçoit SA clé (jeton), rangée dans sa mémoire.
    3. Ensuite l'ESP32 envoie ce jeton dans X-API-KEY : Django sait de quel
       hôpital et de quel appareil vient chaque mesure. Désactiver l'appareil
       coupe son accès sans toucher aux autres.
    """

    TYPES = [("rfid", "Lecteur RFID"), ("temperature", "Thermomètre"), ("balance", "Balance"), ("toise", "Toise")]
    DUREE_CODE = timedelta(days=7)

    hopital = models.ForeignKey(Hopital, related_name="appareils", on_delete=models.CASCADE)
    nom = models.CharField(max_length=60, help_text="ex. Balance – salle de triage 1")
    type = models.CharField(max_length=12, choices=TYPES)
    actif = models.BooleanField(default=True, help_text="Décocher pour bloquer l'appareil (perdu, volé, remplacé).")
    code_activation = models.CharField("code d'activation", max_length=8, unique=True, null=True, blank=True)
    code_cree_le = models.DateTimeField(null=True, blank=True)
    jeton = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    mac = models.CharField("adresse MAC", max_length=17, blank=True)
    active_le = models.DateTimeField("activé le", null=True, blank=True)
    derniere_connexion = models.DateTimeField("dernière connexion", null=True, blank=True)
    derniere_ip = models.GenericIPAddressField("dernière IP", null=True, blank=True)

    class Meta:
        db_table = "appareils"
        ordering = ["nom"]

    def __str__(self):
        return f"{self.nom} ({self.get_type_display()})"

    def nouveau_code(self):
        """Nouveau code (premier appairage ou remplacement) : l'ancienne clé ne marche plus."""
        code = generer_code_activation()
        while Appareil.objects.filter(code_activation=code).exists():
            code = generer_code_activation()
        self.code_activation = code
        self.code_cree_le = timezone.now()
        self.jeton = None
        self.active_le = None
        return code

    @property
    def code_valide(self):
        return bool(self.code_activation and self.code_cree_le
                    and timezone.now() - self.code_cree_le <= self.DUREE_CODE)

    @property
    def etat(self):
        if not self.actif:
            return "désactivé"
        if self.jeton:
            return "activé"
        return "en attente d'activation" if self.code_valide else "code expiré"


class AccesDossier(models.Model):
    """Journal des consultations : qui a ouvert quel dossier, quand et comment."""

    ACTIONS = [
        ("fiche", "Fiche ouverte (personnel)"),
        ("api", "Fiche lue par l'API (personnel)"),
        ("accueil", "Fiche affichée à l'accueil (badge)"),
        ("mon_dossier", "Dossier ouvert par le patient"),
        ("modification", "Dossier modifié"),
    ]

    hopital = models.ForeignKey(Hopital, related_name="acces", on_delete=models.CASCADE)
    patient = models.ForeignKey(Patient, null=True, related_name="acces", on_delete=models.SET_NULL)
    patient_code = models.CharField(max_length=10)          # gardé même si le patient est supprimé
    utilisateur = models.CharField(max_length=150)
    action = models.CharField(max_length=14, choices=ACTIONS)
    details = models.CharField(max_length=200, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    horodatage = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        db_table = "acces_dossiers"
        ordering = ["-horodatage"]
        verbose_name = "accès à un dossier"
        verbose_name_plural = "accès aux dossiers"

    def __str__(self):
        return f"{self.utilisateur} – {self.get_action_display()} {self.patient_code}"


class VerrouConnexion(models.Model):
    """Mots de passe erronés par identifiant : 5 échecs en 15 min → compte bloqué 15 min."""

    identifiant = models.CharField(max_length=150, unique=True)
    echecs = models.PositiveSmallIntegerField(default=0)
    premier_echec = models.DateTimeField(null=True, blank=True)
    bloque_jusqua = models.DateTimeField("bloqué jusqu'à", null=True, blank=True)

    class Meta:
        db_table = "verrous_connexion"
        verbose_name = "verrou de connexion"
        verbose_name_plural = "verrous de connexion"

    def __str__(self):
        return f"{self.identifiant} ({self.echecs} échec(s))"

    @property
    def est_bloque(self):
        return bool(self.bloque_jusqua and self.bloque_jusqua > timezone.now())
