"""
Données existantes → « Hôpital principal ».

Tout ce qui existait avant la version multi-hôpitaux (patients, docteurs,
passages RFID, historique des suppressions, comptes) est rattaché à un premier
hôpital dont la clé API est celle du fichier .env (SANTE_API_KEY) : les ESP32
déjà programmés continuent donc de fonctionner sans changement.

Rôles : administrateur (ancien superutilisateur), utilisateur (ancien is_staff),
patient (compte lié à une fiche). Il n'y a plus de super-administrateur : chaque
administrateur ne gère que son hôpital.
"""
from django.conf import settings
from django.db import migrations


def vers_hopital_principal(apps, schema_editor):
    Hopital = apps.get_model("clinique", "Hopital")
    Profil = apps.get_model("clinique", "Profil")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    modeles = [apps.get_model("clinique", n) for n in ("Patient", "Docteur", "Passage", "Suppression")]

    if not any(m.objects.exists() for m in modeles) and not User.objects.exists():
        return  # nouvelle installation : les hôpitaux se créent avec « creer_hopital »

    hopital, _ = Hopital.objects.get_or_create(
        code="principal",
        defaults={"nom": "Hôpital principal", "cle_api": getattr(settings, "API_KEY", "cle-node-red-a-changer")},
    )
    for m in modeles:
        m.objects.filter(hopital__isnull=True).update(hopital=hopital)

    Patient = apps.get_model("clinique", "Patient")
    comptes_patients = set(Patient.objects.exclude(utilisateur=None).values_list("utilisateur_id", flat=True))
    for user in User.objects.all():
        if user.id in comptes_patients:
            role = "patient"
        elif user.is_superuser:
            role = "admin"
        elif user.is_staff:
            role = "utilisateur"
        else:
            continue
        Profil.objects.get_or_create(utilisateur=user, defaults={"hopital": hopital, "role": role})
        if user.is_superuser:
            user.is_superuser = False      # plus de super-administrateur
            user.is_staff = True
            user.save(update_fields=["is_superuser", "is_staff"])


class Migration(migrations.Migration):
    dependencies = [("clinique", "0005_hopitaux")]
    operations = [migrations.RunPython(vers_hopital_principal, migrations.RunPython.noop)]
