"""
Historique des suppressions.

Chaque suppression d'un patient, d'une mesure, d'une carte RFID, d'une alerte,
d'un rendez-vous ou d'une consultation est enregistrée dans la table
« suppressions » avec l'utilisateur connecté (administration Django ou pages
du personnel) et une copie des données supprimées.
"""
import contextvars

from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.forms.models import model_to_dict

utilisateur_courant = contextvars.ContextVar("utilisateur_courant", default=None)


class UtilisateurCourantMiddleware:
    """Mémorise l'utilisateur de la requête pour l'historique des suppressions."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        jeton = utilisateur_courant.set(getattr(request, "user", None))
        try:
            return self.get_response(request)
        finally:
            utilisateur_courant.reset(jeton)


def _serialisable(valeur):
    if isinstance(valeur, (str, int, float, bool)) or valeur is None:
        return valeur
    return str(valeur)


def _hopital_id(instance):
    """Hôpital de l'objet supprimé (directement, ou par son patient)."""
    if getattr(instance, "hopital_id", None):
        return instance.hopital_id
    from .models import Patient

    patient_id = getattr(instance, "patient_id", None)
    return Patient.objects.filter(pk=patient_id).values_list("hopital_id", flat=True).first()


def journaliser(sender, instance, **kwargs):
    from .models import Suppression

    from .hopitaux import hopital_de

    user = utilisateur_courant.get()
    nom = user.get_username() if user is not None and user.is_authenticated else "système"
    donnees = {k: _serialisable(v) for k, v in model_to_dict(instance).items()}
    Suppression.objects.create(
        hopital_id=_hopital_id(instance) or getattr(hopital_de(user), "id", None),
        utilisateur=nom,
        type_objet=sender._meta.verbose_name,
        identifiant=str(instance.pk),
        description=str(instance)[:250],
        donnees=donnees,
    )


def brancher_signaux():
    from .models import Alerte, CarteRFID, Consultation, Mesure, Patient, RendezVous

    for modele in (Patient, Mesure, CarteRFID, Alerte, RendezVous, Consultation):
        post_delete.connect(journaliser, sender=modele, dispatch_uid=f"journal_{modele.__name__}")
