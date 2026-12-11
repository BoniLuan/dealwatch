from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("monitoring", "0004_integrated_telegram")]

    operations = [
        migrations.AddField(
            model_name="delivery",
            name="hidden_at",
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
    ]
