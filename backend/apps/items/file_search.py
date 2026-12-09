"""
Search inside files: an admin turns it on or off in Settings, Server.

It needs the extractor service (`EXTRACTOR_URL`). While it is off, nothing is
indexed and the indexer waits without its worker (apps.items.indexer_gate);
the passages already indexed stay in the database and come back in search
when it is turned on again.
"""

from django.conf import settings
from django.db.models import F, Q

from apps.core.models import ServerSettings

from .extraction_types import SUPPORTED_MIMES
from .models import Item


def available():
    """Whether this server runs the extractor."""
    return bool(settings.EXTRACTOR_URL)


def switched_on():
    """The admin's choice, whether or not the extractor is there."""
    row = ServerSettings.objects.only("file_search").first()
    return row.file_search if row else True


def enabled():
    """Whether files are indexed and their passages searched."""
    return available() and switched_on()


def switch(on):
    ServerSettings.objects.update_or_create(
        singleton=True, defaults={"file_search": on}
    )


def searchable_uploads():
    """Every upload of a type the extractor reads."""
    return Item.objects.exclude(file="").filter(
        Q(metadata__mime__in=sorted(SUPPORTED_MIMES))
        | Q(metadata__mime__startswith="text/")
    )


def progress():
    """How many of those uploads are done: indexed, or given up on."""
    uploads = searchable_uploads()
    done = uploads.filter(
        file_index__source=F("file"), file_index__retry_at__isnull=True
    )
    return {"indexed": done.count(), "total": uploads.count()}
