"""
The trash: what gets deleted, from the app or an assistant, is kept for
`TRASH_DAYS` days, then deleted for good by `purge_trash`.

Each deletion is one `TrashEntry`: an item (an album with its images), or a
collection with its subcollections and the items only in them. What it took
points at it and is out of reach everywhere else (the default managers skip
it). Its rows in collections and on boards are deleted, so nothing that joins
through them sees it: the entry keeps them (`state`) to put back what still
fits on restore. Boards are the exception, a restored item is no longer on
them; and a published note comes back unpublished, with the same address.
"""

from collections import defaultdict
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.boards.layout import migrate_layout, prune_layout
from apps.boards.models import Board
from apps.events.changes import changed

from . import origin
from .models import Collection, CollectionItem, Item, TrashEntry, free_name, rank_now
from .titles import note_title

TRASH_DAYS = 30


def expires_at(entry):
    return entry.created_at + timedelta(days=TRASH_DAYS)


def _new_entry(owner, kind, title):
    made = origin.current()
    return TrashEntry.objects.create(
        owner=owner,
        kind=kind,
        title=title[:500],
        deleted_by=made.by,
        deleted_via=made.via,
        deleted_logo=made.logo,
    )


def _take_away(items, entry, state):
    """
    Moves `items` (a list) into `entry`: out of their collections, boards and
    album, unpublished, hidden. Their places go in `state`.
    """
    ids = [item.id for item in items]
    for item in items:
        state["items"][str(item.id)] = {
            "status": item.status,
            "inbox_rank": item.inbox_rank,
            "album": str(item.album_id) if item.album_id else None,
            "album_position": item.album_position,
        }
    rows = CollectionItem.objects.filter(item_id__in=ids)
    state["memberships"] += [
        [str(item_id), str(collection_id), rank]
        for item_id, collection_id, rank in rows.values_list(
            "item_id", "collection_id", "rank"
        )
    ]
    rows.delete()
    _off_boards(entry.owner_id, ids)
    # Images in an album taken with it stay in it; one on its own leaves it.
    album_ids = {str(item.id) for item in items if item.kind == Item.Kind.ALBUM}
    Item.everything.filter(id__in=ids).exclude(album_id__in=album_ids).update(
        album=None, album_position=0
    )
    Item.everything.filter(id__in=ids).update(
        trash=entry, published_at=None, updated_at=timezone.now()
    )
    changed(entry.owner_id, items=ids)


def _off_boards(owner_id, item_ids):
    """Takes the items off every board they are on, with their edges."""
    keep = {str(item_id) for item_id in item_ids}
    on_them = Board.items.through.objects.filter(item_id__in=item_ids)
    boards = Board.objects.select_for_update().filter(
        owner_id=owner_id, id__in=on_them.values("board_id")
    )
    for board in boards:
        layout = migrate_layout(board.layout)
        on_board = {node["item"] for node in layout["nodes"] if node["type"] == "item"}
        board.items.remove(*item_ids)
        board.layout = prune_layout(layout, on_board - keep)
        board.revision += 1
        board.save(update_fields=["layout", "revision", "updated_at"])
        changed(owner_id, boards={board.id: board.revision})


def _empty_state():
    return {"items": {}, "collections": {}, "memberships": []}


@transaction.atomic
def trash_items(items):
    """
    Moves `items` (a queryset of one owner's items, not in the trash) to the
    trash, one entry each; an album takes its images with it. Returns the
    entries.
    """
    chosen = list(items.select_for_update())
    taken = {item.id for item in chosen}
    made = []
    for item in chosen:
        # It goes with its album.
        if item.album_id in taken:
            continue
        group = [item]
        if item.kind == Item.Kind.ALBUM:
            group += list(item.album_items.all())
        entry = _new_entry(item.owner, item.kind, _title(item))
        state = _empty_state()
        _take_away(group, entry, state)
        entry.state = state
        entry.save(update_fields=["state", "updated_at"])
        made.append(entry)
    return made


def _title(item):
    """What the trash calls it; empty when the app has to name it."""
    if item.title:
        return item.title
    if item.kind == Item.Kind.LINK:
        return item.metadata.get("title") or item.url
    return note_title(item.body, fallback="") or item.metadata.get("filename", "")


def _subtree(collection):
    """The collection and every collection inside it, at any depth."""
    children = defaultdict(list)
    for id, parent_id in Collection.objects.filter(
        owner_id=collection.owner_id
    ).values_list("id", "parent_id"):
        children[parent_id].append(id)
    found, pending = [], [collection.id]
    while pending:
        current = pending.pop()
        found.append(current)
        pending += children[current]
    return found


@transaction.atomic
def trash_collection(collection):
    """
    Moves the collection to the trash with the collections inside it and the
    items only in them. Items also in another collection or on a board just
    leave these collections. Returns the entry.
    """
    ids = _subtree(collection)
    entry = _new_entry(collection.owner, "collection", collection.name)
    state = _empty_state()
    state["root"] = str(collection.id)
    state["collections"] = {str(id): {} for id in ids}
    state["collections"][str(collection.id)] = {
        "parent": str(collection.parent_id) if collection.parent_id else None
    }

    rows = CollectionItem.objects.filter(collection_id__in=ids)
    inside = set(rows.values_list("item_id", flat=True))
    elsewhere = set(
        CollectionItem.objects.filter(item_id__in=inside)
        .exclude(collection_id__in=ids)
        .values_list("item_id", flat=True)
    ) | set(
        Board.items.through.objects.filter(item_id__in=inside).values_list(
            "item_id", flat=True
        )
    )
    # An album's images go with it, so an album counts as placed when one of
    # them is.
    only_here = list(
        Item.objects.select_for_update()
        .filter(id__in=inside - elsewhere, owner_id=collection.owner_id)
        .exclude(album_id__in=inside)
    )
    # The rows of the items that stay; those of the items taken are saved
    # with them.
    state["memberships"] += [
        [str(item_id), str(collection_id), rank]
        for item_id, collection_id, rank in rows.exclude(
            item_id__in=[item.id for item in only_here]
        ).values_list("item_id", "collection_id", "rank")
    ]
    rows.exclude(item_id__in=[item.id for item in only_here]).delete()

    group = list(only_here)
    for item in only_here:
        if item.kind == Item.Kind.ALBUM:
            group += list(item.album_items.all())
    _take_away(group, entry, state)

    # Out of its parent, so a new one there can take its name.
    Collection.objects.filter(id=collection.id).update(parent=None)
    Collection.objects.filter(id__in=ids).update(trash=entry, updated_at=timezone.now())
    entry.state = state
    entry.save(update_fields=["state", "updated_at"])
    changed(collection.owner_id)
    return entry


@transaction.atomic
def restore(entry):
    """
    Puts back what `entry` took, where it was: a collection under its parent
    (at the top if that one is gone, numbered if its name is taken there),
    items in their collections and album with their status. An organized
    item with no collection left goes back to the inbox. Returns the ids of
    the items restored.
    """
    state = entry.state or _empty_state()
    owner_id = entry.owner_id
    now = timezone.now()

    if root := state.get("root"):
        parent_id = state["collections"].get(root, {}).get("parent")
        parent = Collection.objects.filter(id=parent_id, owner_id=owner_id).first()
        collection = Collection.everything.get(id=root)
        taken = {
            name.lower()
            for name in Collection.objects.filter(
                owner_id=owner_id, parent=parent
            ).values_list("name", flat=True)
        }
        collection.name = free_name(collection.name, taken)
        collection.parent = parent
        collection.save(update_fields=["name", "parent", "updated_at"])
    Collection.everything.filter(trash=entry).update(trash=None, updated_at=now)

    items = list(Item.everything.filter(trash=entry))
    item_ids = [item.id for item in items]
    Item.everything.filter(trash=entry).update(trash=None, updated_at=now)
    places = state["items"]
    for item in items:
        place = places.get(str(item.id), {})
        item.status = place.get("status", Item.Status.INBOX)
        item.inbox_rank = place.get("inbox_rank", item.inbox_rank)
        album = place.get("album")
        if album and Item.objects.filter(id=album, owner_id=owner_id).exists():
            item.album_id, item.album_position = album, place["album_position"]
    Item.everything.bulk_update(
        items, ["status", "inbox_rank", "album", "album_position"]
    )

    _put_back_memberships(owner_id, state["memberships"], set(map(str, item_ids)))

    # Organized but nowhere to be: back on top of the inbox.
    Item.objects.filter(
        id__in=item_ids,
        status=Item.Status.ORGANIZED,
        album__isnull=True,
        collections__isnull=True,
        boards__isnull=True,
    ).update(status=Item.Status.INBOX, inbox_rank=rank_now())
    entry.delete()
    changed(owner_id, items=item_ids)
    return item_ids


def _put_back_memberships(owner_id, memberships, restored):
    """
    The saved rows whose item and collection are both here now. The entry's
    own items get all of theirs back; any other item only while it is still
    organized (archived or sent back, it left its collections since).
    """
    if not memberships:
        return
    item_ids = {item_id for item_id, _, _ in memberships}
    live_items = {
        str(id)
        for id in Item.objects.filter(owner_id=owner_id, id__in=item_ids)
        .filter(Q(id__in=restored) | Q(status=Item.Status.ORGANIZED))
        .values_list("id", flat=True)
    }
    live_collections = {
        str(id)
        for id in Collection.objects.filter(
            owner_id=owner_id, id__in={c for _, c, _ in memberships}
        ).values_list("id", flat=True)
    }
    CollectionItem.objects.bulk_create(
        [
            CollectionItem(item_id=item_id, collection_id=collection_id, rank=rank)
            for item_id, collection_id, rank in memberships
            if item_id in live_items and collection_id in live_collections
        ],
        ignore_conflicts=True,
    )


def delete_for_good(entries):
    """Deletes the entries and everything they took, files included."""
    for entry in entries:
        with transaction.atomic():
            # Items first, so their signals remove their files; an album's
            # images go with it.
            Item.everything.filter(trash=entry).delete()
            Collection.everything.filter(trash=entry).delete()
            entry.delete()


def purge_trash():
    """Deletes for good what has been in the trash for over `TRASH_DAYS`."""
    cutoff = timezone.now() - timedelta(days=TRASH_DAYS)
    delete_for_good(list(TrashEntry.objects.filter(created_at__lt=cutoff)))
