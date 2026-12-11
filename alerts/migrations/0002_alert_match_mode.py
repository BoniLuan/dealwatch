from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0001_initial")]

    operations = [
        migrations.AddField(
            model_name="alert",
            name="match_mode",
            field=models.CharField(
                choices=[("flexible", "Flexível — recomendado"), ("precise", "Precisa — comportamento original")],
                db_default="precise",
                default="flexible",
                max_length=8,
                verbose_name="Modo de matching",
            ),
        ),
    ]
