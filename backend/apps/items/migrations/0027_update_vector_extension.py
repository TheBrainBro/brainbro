from django.db import migrations


class Migration(migrations.Migration):
    """Move existing databases to the pgvector version of the Postgres image.

    A newer image only brings the extension's library; the SQL side stays on
    the version it was created with until it is updated. On a fresh database,
    or when the image has no newer version, this does nothing.
    """

    dependencies = [
        ("items", "0026_public_slug_with_periods"),
    ]

    operations = [
        migrations.RunSQL(
            "ALTER EXTENSION vector UPDATE;",
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
