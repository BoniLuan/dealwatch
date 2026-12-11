from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("alerts", "0002_alert_match_mode")]

    operations = [
        migrations.AddField(
            model_name="alert",
            name="allow_unconfirmed_price",
            field=models.BooleanField(
                db_default=False, default=False,
                help_text="Se houver um preço máximo, o limite não poderá ser verificado nessas publicações.",
                verbose_name="Aceitar ofertas sem preço confirmado",
            ),
        ),
    ]
