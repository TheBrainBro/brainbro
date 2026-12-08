from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0015_alter_apitoken_options_alter_oauthclient_options")
    ]

    operations = [
        migrations.AddField(
            model_name="apitoken",
            name="memory_collection_id",
            field=models.UUIDField(blank=True, editable=False, null=True),
        ),
    ]
