"""
Administration (/admin/) : chaque administrateur ne gère QUE son hôpital.

- Seuls les comptes de rôle « admin » entrent dans /admin/ (pas de super-administrateur).
- Chaque liste est filtrée sur l'hôpital de l'administrateur connecté.
- Les objets créés sont rattachés automatiquement à son hôpital.
- Les listes déroulantes (patient, docteur, compte…) ne proposent que son hôpital.
"""
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError

from .hopitaux import est_admin, hopital_de
from .securite import FormulaireConnexion
from .models import (
    AccesDossier,
    VerrouConnexion,
    Alerte,
    Appareil,
    CarteRFID,
    Consultation,
    Docteur,
    Hopital,
    Mesure,
    Paiement,
    Passage,
    Patient,
    Profil,
    RendezVous,
)

admin.site.unregister(Group)
admin.site.unregister(User)

# Accès à /admin/ : administrateurs d'hôpital uniquement
admin.site.has_permission = lambda request: est_admin(request.user)
admin.site.login_form = FormulaireConnexion     # même verrouillage (5 essais) que les autres pages

_contexte_origine = admin.site.each_context


def _contexte(request):
    contexte = _contexte_origine(request)
    hopital = hopital_de(request.user)
    titre = f"{hopital.nom} – administration" if hopital else "Santé connectée – administration"
    contexte.update(site_header=titre, site_title=titre)
    return contexte


admin.site.each_context = _contexte

# Pour chaque modèle lié : comment remonter jusqu'à l'hôpital
FILTRES_LISTES = {
    Patient: "hopital",
    Docteur: "hopital",
    Consultation: "patient__hopital",
    User: "profil__hopital",
}


class ParHopital(admin.ModelAdmin):
    """Filtre tout sur l'hôpital de l'administrateur connecté."""

    chemin_hopital = "hopital"   # ex. "patient__hopital" pour une mesure

    def get_queryset(self, request):
        hopital = hopital_de(request.user)
        qs = super().get_queryset(request)
        return qs.filter(**{self.chemin_hopital: hopital}) if hopital else qs.none()

    def save_model(self, request, obj, form, change):
        if self.chemin_hopital == "hopital":
            obj.hopital = hopital_de(request.user)
        super().save_model(request, obj, form, change)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        return filtrer_choix(db_field, request, kwargs) or super().formfield_for_foreignkey(db_field, request, **kwargs)

    # Les droits viennent du rôle « admin » de l'hôpital, pas des permissions Django
    def has_module_permission(self, request):
        return est_admin(request.user)

    def has_view_permission(self, request, obj=None):
        return est_admin(request.user)

    has_add_permission = has_module_permission
    has_change_permission = has_view_permission
    has_delete_permission = has_view_permission


def filtrer_choix(db_field, request, kwargs):
    """Limite une liste déroulante aux objets du même hôpital."""
    modele = db_field.related_model
    hopital = hopital_de(request.user)
    if modele in FILTRES_LISTES:
        qs = modele.objects.filter(**{FILTRES_LISTES[modele]: hopital})
        if modele is User:
            qs = qs.filter(profil__role="patient")   # le compte « Mon dossier » d'un patient
        kwargs["queryset"] = qs
        return db_field.formfield(**kwargs)
    return None


class FiltreHopitalInline:
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        return filtrer_choix(db_field, request, kwargs) or super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_view_permission(self, request, obj=None):
        return est_admin(request.user)

    has_add_permission = has_change_permission = has_delete_permission = has_view_permission


# ---------------------------------------------------------------- mon hôpital

@admin.register(Hopital)
class HopitalAdmin(ParHopital):
    """L'administrateur modifie le nom, la couleur et le logo de SON hôpital."""

    chemin_hopital = "pk"
    fields = ("nom", "code", "couleur", "logo", "cle_api")
    readonly_fields = ("code", "cle_api")
    list_display = ("nom", "code", "couleur")

    def get_queryset(self, request):
        hopital = hopital_de(request.user)
        return Hopital.objects.filter(pk=hopital.pk) if hopital else Hopital.objects.none()

    def changelist_view(self, request, extra_context=None):
        # Un seul hôpital par administrateur : on ouvre directement sa fiche
        from django.shortcuts import redirect

        hopital = hopital_de(request.user)
        if hopital and est_admin(request.user):
            return redirect("admin:clinique_hopital_change", hopital.pk)
        return super().changelist_view(request, extra_context)

    def has_add_permission(self, request):
        return False      # un hôpital se crée avec « python manage.py creer_hopital »

    def has_delete_permission(self, request, obj=None):
        return False

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "couleur":
            kwargs["widget"] = forms.TextInput(attrs={"type": "color"})
        return super().formfield_for_dbfield(db_field, request, **kwargs)


# ---------------------------------------------------------------- comptes

class FormulaireProfil(forms.ModelForm):
    def has_changed(self):
        # Le rôle proposé par défaut doit être enregistré même s'il n'a pas été modifié
        return True

class ProfilInline(FiltreHopitalInline, admin.StackedInline):
    model = Profil
    form = FormulaireProfil
    fields = ("role",)
    can_delete = False
    min_num = 1
    max_num = 1


@admin.register(User)
class CompteAdmin(ParHopital, UserAdmin):
    """Comptes de l'hôpital : personnel (admin, utilisateur) et patients."""

    chemin_hopital = "profil__hopital"
    inlines = [ProfilInline]
    list_display = ("username", "first_name", "last_name", "role", "is_active", "last_login")
    list_filter = ("profil__role", "is_active")
    actions = ["debloquer"]

    @admin.action(description="Débloquer les comptes sélectionnés (après 5 mots de passe erronés)")
    def debloquer(self, request, queryset):
        noms = [u.username.lower() for u in queryset]
        nb, _ = VerrouConnexion.objects.filter(identifiant__in=noms).delete()
        self.message_user(request, f"{nb} compte(s) débloqué(s).")
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Informations", {"fields": ("first_name", "last_name", "email")}),
        ("Accès", {"fields": ("is_active",)}),
    )
    add_fieldsets = ((None, {"classes": ("wide",), "fields": ("username", "password1", "password2")}),)

    @admin.display(description="rôle", ordering="profil__role")
    def role(self, obj):
        profil = getattr(obj, "profil", None)
        return profil.get_role_display() if profil else "–"

    def save_formset(self, request, form, formset, change):
        for profil in formset.save(commit=False):
            profil.hopital = hopital_de(request.user)
            profil.save()
        formset.save_m2m()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        user = form.instance
        role = Profil.objects.filter(utilisateur=user).values_list("role", flat=True).first()
        user.is_staff = role in ("admin", "utilisateur")
        user.is_superuser = False
        user.save(update_fields=["is_staff", "is_superuser"])

    def has_delete_permission(self, request, obj=None):
        # un administrateur ne peut pas supprimer son propre compte
        return est_admin(request.user) and obj != request.user


# ---------------------------------------------------------------- données médicales

class CarteInline(FiltreHopitalInline, admin.TabularInline):
    model = CarteRFID
    extra = 0


@admin.register(Patient)
class PatientAdmin(ParHopital):
    list_display = ("code", "prenom", "nom", "date_naissance", "groupe_sanguin", "rhesus", "chambre", "medecin")
    search_fields = ("code", "nom", "prenom")
    list_filter = ("groupe_sanguin", "rhesus", "sexe")
    exclude = ("hopital",)
    inlines = [CarteInline]

    def get_form(self, request, obj=None, **kwargs):
        Formulaire = super().get_form(request, obj, **kwargs)
        hopital = hopital_de(request.user)

        class FormulairePatient(Formulaire):
            def clean_code(self):
                code = self.cleaned_data["code"].upper()
                autres = Patient.objects.filter(hopital=hopital, code=code).exclude(pk=self.instance.pk)
                if autres.exists():
                    raise ValidationError("Ce Patient_ID existe déjà dans votre hôpital.")
                return code

        return FormulairePatient


@admin.register(CarteRFID)
class CarteAdmin(ParHopital):
    chemin_hopital = "patient__hopital"
    list_display = ("uid", "patient", "active", "date_emission")
    search_fields = ("uid", "patient__code", "patient__nom")
    list_filter = ("active",)


@admin.register(Docteur)
class DocteurAdmin(ParHopital):
    list_display = ("nom", "prenom", "specialite")
    exclude = ("hopital",)


@admin.register(RendezVous)
class RendezVousAdmin(ParHopital):
    chemin_hopital = "patient__hopital"
    list_display = ("date_heure", "patient", "docteur", "motif")
    list_filter = (("docteur", admin.RelatedOnlyFieldListFilter),)


@admin.register(Consultation)
class ConsultationAdmin(ParHopital):
    chemin_hopital = "patient__hopital"
    list_display = ("date", "patient", "docteur", "diagnostic")


@admin.register(Paiement)
class PaiementAdmin(ParHopital):
    chemin_hopital = "consultation__patient__hopital"
    list_display = ("date", "consultation", "montant", "mode")


@admin.register(Mesure)
class MesureAdmin(ParHopital):
    chemin_hopital = "patient__hopital"
    list_display = ("horodatage", "patient", "systolique", "diastolique", "pouls", "spo2", "temperature",
                    "poids_kg", "taille_cm", "source", "niveau", "validee", "validee_par")
    list_filter = ("source", "niveau", "validee")
    search_fields = ("patient__code",)


@admin.register(Alerte)
class AlerteAdmin(ParHopital):
    chemin_hopital = "patient__hopital"
    list_display = ("horodatage", "patient", "type", "niveau", "message", "acquittee")
    list_filter = ("niveau", "type", "acquittee")
    readonly_fields = ("mesure",)


@admin.register(Passage)
class PassageAdmin(ParHopital):
    list_display = ("horodatage", "uid", "patient", "accepte")
    list_filter = ("accepte",)
    exclude = ("hopital",)


# ---------------------------------------------------------------- équipements achetés

@admin.register(Appareil)
class AppareilAdmin(ParHopital):
    """
    Relier un équipement à l'hôpital : on l'ajoute ici, puis on tape le code
    d'activation affiché sur le portail Wi-Fi de l'ESP32.
    """

    list_display = ("nom", "type", "etat_affiche", "code_affiche", "mac", "derniere_connexion")
    list_filter = ("type", "actif")
    fields = ("nom", "type", "actif", "instructions", "mac", "active_le", "derniere_connexion", "derniere_ip")
    readonly_fields = ("instructions", "mac", "active_le", "derniere_connexion", "derniere_ip")
    actions = ["generer_nouveau_code"]

    @admin.display(description="état")
    def etat_affiche(self, obj):
        return obj.etat

    @admin.display(description="code d'activation")
    def code_affiche(self, obj):
        return f"{obj.code_activation[:4]}-{obj.code_activation[4:]}" if obj.code_valide else "–"

    @admin.display(description="activation")
    def instructions(self, obj):
        from django.utils.html import format_html

        if obj is None or obj.pk is None:
            return "Le code d'activation sera créé à l'enregistrement."
        if obj.jeton:
            return format_html("Appareil activé le {}. Pour le remplacer ou le réinitialiser : "
                               "action « Générer un nouveau code ».",
                               obj.active_le.strftime("%Y-%m-%d %H:%M") if obj.active_le else "?")
        if not obj.code_valide:
            return "Code expiré : action « Générer un nouveau code » dans la liste des appareils."
        return format_html(
            '<div style="font-size:1.6rem;font-weight:700;letter-spacing:.15em">{}-{}</div>'
            "<ol style='margin:.5rem 0 0 1rem'>"
            "<li>Alimentez l'appareil : il crée le Wi-Fi <b>Sante-XXXX</b> (mot de passe <b>sante1234</b>).</li>"
            "<li>Connectez un téléphone à ce Wi-Fi : la page de configuration s'ouvre (sinon http://192.168.4.1).</li>"
            "<li>« Configure WiFi » : choisissez le Wi-Fi de l'hôpital, son mot de passe, l'adresse du serveur "
            "et ce code, puis « Save ».</li></ol>"
            "<div style='color:#666'>Valable 7 jours, une seule fois.</div>",
            obj.code_activation[:4], obj.code_activation[4:],
        )

    def save_model(self, request, obj, form, change):
        if not change:
            obj.nouveau_code()
        super().save_model(request, obj, form, change)

    @admin.action(description="Générer un nouveau code d'activation (l'ancienne clé de l'appareil ne marchera plus)")
    def generer_nouveau_code(self, request, queryset):
        for appareil in queryset:
            appareil.nouveau_code()
            appareil.save()
        self.message_user(request, f"{queryset.count()} nouveau(x) code(s) créé(s). "
                                   "Ouvrez l'appareil pour voir son code.")


@admin.register(AccesDossier)
class AccesDossierAdmin(ParHopital):
    """Journal des accès : lecture seule (personne ne peut l'effacer ni le modifier)."""

    list_display = ("horodatage", "utilisateur", "patient_code", "action", "details", "ip")
    list_filter = ("action",)
    search_fields = ("patient_code", "utilisateur")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
