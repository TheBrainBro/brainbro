from datetime import timedelta

import pytest
from django.core.files.base import ContentFile
from django.utils import timezone

from apps.accounts.quota import storage_used
from apps.boards.layout import empty_layout
from apps.boards.models import Board
from apps.history.models import Revision
from apps.items.models import Collection, Item, TrashEntry
from apps.items.origin import Source, acting
from apps.items.trash import purge_trash, trash_collection, trash_items
from apps.public.handles import public_handle
from apps.public.publishing import publish


def note(owner, body="x", status=Item.Status.INBOX, collections=()):
    item = Item.objects.create(owner=owner, kind="note", body=body, status=status)
    item.collections.set(collections)
    return item


def delete(api, *items):
    return api.post(
        "/api/items/triage/",
        {"ids": [str(item.id) for item in items], "action": "delete"},
        format="json",
    )


def entries(api):
    return api.get("/api/trash/").json()["results"]


def restore(api, entry_id):
    return api.post(f"/api/trash/{entry_id}/restore/")


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


def test_deleting_moves_an_item_to_the_trash_and_hides_it(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    item = note(user, "Trip plan", Item.Status.ORGANIZED, [work])

    response = delete(api, item).json()
    assert response == {"deleted": 1, "trash": [str(TrashEntry.objects.get().id)]}

    assert api.get(f"/api/items/{item.id}/").status_code == 404
    assert api.get("/api/items/").json()["count"] == 0
    assert api.get("/api/items/?q=trip").json()["count"] == 0
    listed = api.get("/api/collections/").json()["results"]
    assert listed[0]["item_count"] == 0
    [entry] = entries(api)
    assert (entry["kind"], entry["title"]) == ("note", "Trip plan")
    assert entry["item_count"] == 1
    assert (entry["deleted_by"], entry["deleted_via"]) == ("", "web")
    assert entry["expires_at"] > entry["deleted_at"]


def test_restoring_puts_an_item_back_where_it_was(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    home = Collection.objects.create(owner=user, name="Home")
    item = note(user, status=Item.Status.ORGANIZED, collections=[work, home])
    inbox = note(user)
    inbox_rank = Item.objects.get(id=inbox.id).inbox_rank
    delete(api, item, inbox)

    for entry in entries(api):
        assert restore(api, entry["id"]).status_code == 200

    item.refresh_from_db()
    inbox.refresh_from_db()
    assert item.status == "organized"
    assert set(item.collections.all()) == {work, home}
    assert (inbox.status, inbox.inbox_rank) == ("inbox", inbox_rank)
    assert not TrashEntry.objects.exists()


def test_an_item_whose_collection_is_gone_comes_back_to_the_inbox(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    item = note(user, status=Item.Status.ORGANIZED, collections=[work])
    delete(api, item)
    work.delete()

    restore(api, entries(api)[0]["id"])

    item.refresh_from_db()
    assert item.status == "inbox"


def test_deleting_takes_an_item_off_its_boards_for_good(api, user):
    item = note(user, status=Item.Status.ORGANIZED)
    other = note(user, status=Item.Status.ORGANIZED)
    board = Board.objects.create(
        owner=user,
        title="Ideas",
        layout={
            **empty_layout(),
            "nodes": [
                {"id": "a", "type": "item", "item": str(item.id), "x": 0, "y": 0},
                {"id": "b", "type": "item", "item": str(other.id), "x": 0, "y": 0},
            ],
            "edges": [{"id": "e", "source": "a", "target": "b"}],
        },
    )
    board.items.add(item, other)

    delete(api, item)

    board.refresh_from_db()
    assert [node["id"] for node in board.layout["nodes"]] == ["b"]
    assert board.layout["edges"] == []
    assert list(board.items.all()) == [other]
    assert board.revision == 2

    restore(api, entries(api)[0]["id"])
    item.refresh_from_db()
    assert item.status == "inbox"
    assert not item.boards.exists()


def test_a_published_note_comes_back_unpublished_with_its_address(api, user):
    item = note(user, "# Trip")
    publish(item, slug="trip")
    page = f"/api/public/notes/{public_handle(user)}/trip/"
    assert api.get(page).status_code == 200
    delete(api, item)

    item = Item.everything.get(id=item.id)
    assert item.published_at is None
    assert api.get(page).status_code == 404
    # Its address stays its own while it is in the trash.
    other = note(user, "# Trip")
    assert publish(other).public_slug == "trip-2"

    restore(api, entries(api)[0]["id"])
    item.refresh_from_db()
    assert (item.published_at, item.public_slug) == (None, "trip")


def test_an_album_goes_to_the_trash_and_back_with_its_images(api, user):
    images = [
        Item.objects.create(owner=user, kind="image", title=str(i)) for i in range(2)
    ]
    album = api.post(
        "/api/items/albums/", {"items": [str(i.id) for i in images]}, format="json"
    ).json()

    delete(api, Item.objects.get(id=album["id"]))

    [entry] = entries(api)
    assert (entry["kind"], entry["item_count"]) == ("album", 3)
    assert not Item.objects.exists()

    restore(api, entry["id"])
    restored = api.get(f"/api/items/{album['id']}/").json()
    assert [image["id"] for image in restored["album_items"]] == [
        str(image.id) for image in images
    ]


def test_an_image_deleted_from_an_album_goes_back_into_it(api, user):
    images = [
        Item.objects.create(owner=user, kind="image", title=str(i)) for i in range(3)
    ]
    album = api.post(
        "/api/items/albums/", {"items": [str(i.id) for i in images]}, format="json"
    ).json()

    delete(api, images[1])
    album_items = api.get(f"/api/items/{album['id']}/").json()["album_items"]
    assert len(album_items) == 2

    restore(api, entries(api)[0]["id"])
    images[1].refresh_from_db()
    assert (str(images[1].album_id), images[1].album_position) == (album["id"], 1)


def test_a_collection_goes_to_the_trash_with_what_is_only_in_it(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    clients = Collection.objects.create(owner=user, name="Clients", parent=work)
    acme = Collection.objects.create(owner=user, name="Acme", parent=clients)
    home = Collection.objects.create(owner=user, name="Home")
    note(user, status=Item.Status.ORGANIZED, collections=[acme])
    shared = note(user, status=Item.Status.ORGANIZED, collections=[work, home])
    on_board = note(user, status=Item.Status.ORGANIZED, collections=[work])
    Board.objects.create(owner=user, title="Ideas").items.add(on_board)

    assert api.delete(f"/api/collections/{clients.id}/").status_code == 204
    assert api.delete(f"/api/collections/{work.id}/").status_code == 204

    assert list(Collection.objects.all()) == [home]
    assert set(Item.objects.all()) == {shared, on_board}
    assert list(shared.collections.all()) == [home]
    assert not on_board.collections.exists()
    first, last = entries(api)
    assert (first["title"], first["collection_count"]) == ("Work", 1)
    assert (last["title"], last["collection_count"], last["item_count"]) == (
        "Clients",
        2,
        1,
    )


def test_restoring_a_collection_brings_back_its_tree_and_items(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    clients = Collection.objects.create(owner=user, name="Clients", parent=work)
    acme = Collection.objects.create(owner=user, name="Acme", parent=clients)
    home = Collection.objects.create(owner=user, name="Home")
    alone = note(user, status=Item.Status.ORGANIZED, collections=[acme])
    shared = note(user, status=Item.Status.ORGANIZED, collections=[clients, home])
    entry = trash_collection(clients)

    restore(api, entry.id)

    clients.refresh_from_db()
    acme.refresh_from_db()
    assert (clients.parent, acme.parent) == (work, clients)
    assert list(alone.collections.all()) == [acme]
    assert set(shared.collections.all()) == {clients, home}


def test_a_restored_collection_whose_parent_is_gone_goes_to_the_top(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    clients = Collection.objects.create(owner=user, name="Clients", parent=work)
    entry = trash_collection(clients)
    work.delete()
    Collection.objects.create(owner=user, name="clients")

    restore(api, entry.id)

    clients.refresh_from_db()
    assert (clients.parent, clients.name) == (None, "Clients 2")


def test_a_new_collection_can_take_the_name_of_one_in_the_trash(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    clients = Collection.objects.create(owner=user, name="Clients", parent=work)
    api.delete(f"/api/collections/{clients.id}/")

    response = api.post(
        "/api/collections/", {"name": "Clients", "parent": str(work.id)}, format="json"
    )
    assert response.status_code == 201


def test_deleting_for_good(api, user, media):
    item = note(user)
    item.file.save("a.txt", ContentFile(b"hello"))
    stored = media / item.file.name
    delete(api, item)
    [entry] = entries(api)

    assert api.delete(f"/api/trash/{entry['id']}/").status_code == 204

    assert not Item.everything.exists()
    assert not stored.exists()


def test_emptying_the_trash(api, user):
    work = Collection.objects.create(owner=user, name="Work")
    note(user, status=Item.Status.ORGANIZED, collections=[work])
    delete(api, note(user))
    api.delete(f"/api/collections/{work.id}/")

    assert api.post("/api/trash/empty/").json() == {"deleted": 2}
    assert not Item.everything.exists()
    assert not Collection.everything.exists()


def test_the_trash_is_only_its_owners(api, other_user):
    theirs = note(other_user)
    trash_items(Item.objects.filter(id=theirs.id))
    entry = TrashEntry.objects.get()

    assert entries(api) == []
    assert restore(api, entry.id).status_code == 404
    assert api.delete(f"/api/trash/{entry.id}/").status_code == 404
    api.post("/api/trash/empty/")
    assert TrashEntry.objects.exists()


def test_what_an_assistant_deletes_says_so(user):
    item = note(user)
    with acting(Source.MCP, by="Claude", logo="claude"):
        trash_items(Item.objects.filter(id=item.id))
    entry = TrashEntry.objects.get()
    assert (entry.deleted_by, entry.deleted_via, entry.deleted_logo) == (
        "Claude",
        "mcp",
        "claude",
    )


def test_old_entries_are_deleted_for_good(user):
    old, recent = note(user), note(user)
    trash_items(Item.objects.filter(id=old.id))
    TrashEntry.objects.update(created_at=timezone.now() - timedelta(days=31))
    trash_items(Item.objects.filter(id=recent.id))

    purge_trash()

    assert list(Item.everything.all()) == [recent]
    assert TrashEntry.objects.count() == 1


def test_the_trash_still_counts_for_the_quota(user, media):
    item = note(user)
    item.file.save("a.txt", ContentFile(b"hello"))
    trash_items(Item.objects.filter(id=item.id))
    assert storage_used(user) == 5


def test_the_history_of_a_note_in_the_trash_is_out_of_reach(api, user):
    item = note(user)
    revision = Revision.objects.create(owner=user, item=item, title="", body="x")
    delete(api, item)

    assert api.get(f"/api/revisions/?item={item.id}").json()["results"] == []
    assert api.post(f"/api/revisions/{revision.id}/restore/").status_code == 404


def test_an_untitled_note_is_named_by_its_first_line(api, user):
    delete(api, note(user, "# Trip to *Lisbon*\n\nFlights"))
    assert entries(api)[0]["title"] == "Trip to Lisbon"
