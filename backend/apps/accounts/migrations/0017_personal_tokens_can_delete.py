from django.db import migrations


def add_delete(apps, schema_editor):
    """
    A personal token can do everything, so it gets the new Delete permission.
    Connected apps don't: their user turns it on.
    """
    ApiToken = apps.get_model("accounts", "ApiToken")
    for token in ApiToken.objects.filter(client__isnull=True):
        if "delete" not in token.permissions:
            token.permissions = [*token.permissions, "delete"]
            token.save(update_fields=["permissions"])


def remove_delete(apps, schema_editor):
    ApiToken = apps.get_model("accounts", "ApiToken")
    for token in ApiToken.objects.filter(client__isnull=True):
        if "delete" in token.permissions:
            token.permissions = [p for p in token.permissions if p != "delete"]
            token.save(update_fields=["permissions"])


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0016_token_collection_ids"),
    ]

    operations = [
        migrations.RunPython(add_delete, remove_delete),
    ]
