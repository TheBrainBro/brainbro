"""
Items related to a note: other items whose text means something close to
it, found through the vectors their chunks already have (see `embeddings`),
so nothing is sent to the embedder.

Each item counts by its chunk closest to any chunk of the note, and comes
with that chunk's text: the passage that makes it related. The note's chunks
are remade a minute or so after it changes, so suggestions follow what it
said then, not every keystroke.
"""

from django.db.models import F, Window
from django.db.models.functions import Least, RowNumber
from pgvector.django import CosineDistance

from . import embedder
from .models import Item, ItemChunk
from .search import MEANING_THRESHOLD

RELATED_LIMIT = 5
# The first chunks of a long note (~6k characters) are enough to know what
# it is about, and each one adds a comparison with every other chunk.
SOURCE_CHUNKS = 16


def related_to(item, limit=RELATED_LIMIT):
    """`[(item id, chunk text)]`, closest first, for the items related to `item`."""
    if not embedder.enabled():
        return []
    sources = list(
        item.chunks.order_by("position").values_list("embedding", flat=True)[
            :SOURCE_CHUNKS
        ]
    )
    if not sources:
        return []
    # Archived items count: an old decision is what is easiest to forget.
    # Sample content is the app's, and an album's images go through the album.
    candidates = (
        Item.objects.filter(owner=item.owner, is_sample=False, album__isnull=True)
        .exclude(id=item.id)
        .order_by()
        .values("id")
    )
    distances = [CosineDistance("embedding", vector) for vector in sources]
    distance = Least(*distances) if len(distances) > 1 else distances[0]
    closest = (
        ItemChunk.objects.filter(item__in=candidates)
        .annotate(
            distance=distance,
            hit=Window(
                RowNumber(),
                partition_by=F("item_id"),
                order_by=[F("distance").asc(), F("position").asc()],
            ),
        )
        .filter(distance__lt=1 - MEANING_THRESHOLD, hit=1)
        .order_by("distance", "item_id")
        .values_list("item_id", "text")[:limit]
    )
    return list(closest)


def passage(text, item):
    """A chunk's text without the title every chunk starts with."""
    first, _, rest = text.partition("\n")
    title = (item.title or (item.metadata or {}).get("title") or "").strip()
    if rest and title and title.startswith(first):
        return rest
    return text
