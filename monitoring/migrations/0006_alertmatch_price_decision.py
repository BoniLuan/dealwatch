from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("monitoring", "0005_delivery_hidden_at")]

    operations = [
        migrations.AddField(
            model_name="alertmatch",
            name="price_decision",
            field=models.JSONField(blank=True, editable=False, null=True),
        ),
    ]
