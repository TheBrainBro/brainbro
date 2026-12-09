from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0015_alter_apitoken_options_alter_oauthclient_options"),
    ]

    operations = [
        migrations.AddField(
            model_name="apitoken",
            name="collection_ids",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="authorizationcode",
            name="collection_ids",
            field=models.JSONField(blank=True, null=True),
        ),
    ]
