import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("clinique", "0006_hopital_par_defaut")]

    operations = [
        migrations.AlterField(
            model_name=nom, name="hopital",
            field=models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                    related_name=lien, to="clinique.hopital"),
        )
        for nom, lien in (("docteur", "docteurs"), ("patient", "patients"), ("passage", "passages"))
    ]
