from django.db import migrations


def valider_existantes(apps, schema_editor):
    # Les mesures déjà au dossier avant cette version sont considérées comme validées.
    apps.get_model("clinique", "Mesure").objects.update(validee=True, validee_par="reprise des données")


class Migration(migrations.Migration):
    dependencies = [("clinique", "0009_niveau1")]
    operations = [migrations.RunPython(valider_existantes, migrations.RunPython.noop)]
