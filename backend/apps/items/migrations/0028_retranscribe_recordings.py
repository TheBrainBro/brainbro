from django.db import migrations
from django.utils import timezone


def retranscribe(apps, schema_editor):
    """Queue recordings transcribed with Whisper again, for TinyASR (#457)."""
    FileIndex = apps.get_model("items", "FileIndex")
    ItemPassage = apps.get_model("items", "ItemPassage")
    recordings = FileIndex.objects.filter(item__kind="audio")
    ItemPassage.objects.filter(item_id__in=recordings.values("item_id")).delete()
    recordings.update(retry_at=timezone.now(), cursor=0, attempts=0)


class Migration(migrations.Migration):
    dependencies = [
        ("items", "0027_update_vector_extension"),
    ]

    operations = [
        migrations.RunPython(retranscribe, migrations.RunPython.noop),
    ]
