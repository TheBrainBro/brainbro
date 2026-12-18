import pytest

from apps.items import embedder, embeddings
from apps.items.models import Item
from apps.items.related import RELATED_LIMIT
from apps.items.trash import trash_items

from .test_semantic_search import fake_vector


@pytest.fixture
def fake_embedder(settings, monkeypatch):
    settings.EMBEDDER_URL = "http://embedder.test"
    monkeypatch.setattr(
        embedder, "embed", lambda texts, timeout=None: [fake_vector(t) for t in texts]
    )


def note(user, body, **fields):
    return Item.objects.create(owner=user, kind="note", body=body, **fields)


def related(api, item):
    response = api.get(f"/api/items/{item.id}/related/")
    assert response.status_code == 200
    return response.json()


def ids(results):
    return [result["item"]["id"] for result in results]


def test_finds_items_close_in_meaning(api, user, fake_embedder):
    plan = note(user, "Planning the paris trip with the family")
    trip = note(user, "Vacaciones en Francia")
    note(user, "Lista de la compra")
    embeddings.embed_stale()

    assert ids(related(api, plan)) == [str(trip.id)]


def test_each_one_comes_with_the_passage_that_relates_it(api, user, fake_embedder):
    plan = note(user, "Planning the paris trip")
    travel = "Viaje por Francia con la familia. " * 6
    link = Item.objects.create(
        owner=user,
        kind="link",
        url="https://example.com/guide",
        title="A guide",
        body="Recipes for dinner. " * 15 + "\n\n" + travel,
    )
    embeddings.embed_stale()

    [result] = related(api, plan)
    assert result["item"]["id"] == str(link.id)
    # The chunk about the trip, without the title every chunk starts with.
    assert result["passage"] == travel.strip()


def test_closest_first(api, user, fake_embedder):
    plan = note(user, "paris trip vacaciones")
    far = note(user, "paris trip notes")
    close = note(user, "paris trip vacaciones francia")
    embeddings.embed_stale()

    assert ids(related(api, plan)) == [str(close.id), str(far.id)]


def test_a_few_at_most(api, user, fake_embedder):
    plan = note(user, "Planning the paris trip")
    for _ in range(RELATED_LIMIT + 2):
        note(user, "Vacaciones en Francia")
    embeddings.embed_stale()

    assert len(related(api, plan)) == RELATED_LIMIT


def test_archived_items_count(api, user, fake_embedder):
    plan = note(user, "Planning the paris trip")
    old = note(user, "Vacaciones en Francia", status=Item.Status.ARCHIVED)
    embeddings.embed_stale()

    assert ids(related(api, plan)) == [str(old.id)]


def test_leaves_out_trash_samples_and_other_users(api, user, other_user, fake_embedder):
    plan = note(user, "Planning the paris trip")
    trashed = note(user, "Vacaciones en Francia")
    note(user, "Viaje por Francia", is_sample=True)
    note(other_user, "Vacaciones en Francia")
    embeddings.embed_stale()
    trash_items(Item.objects.filter(id=trashed.id))

    assert related(api, plan) == []


def test_empty_without_the_embedder(api, user, settings):
    settings.EMBEDDER_URL = ""
    plan = note(user, "Planning the paris trip")
    note(user, "Vacaciones en Francia")

    assert related(api, plan) == []


def test_empty_until_the_note_has_chunks(api, user, fake_embedder):
    note(user, "Vacaciones en Francia")
    embeddings.embed_stale()
    plan = note(user, "Planning the paris trip")

    assert related(api, plan) == []


def test_only_for_the_users_items(api, other_user, fake_embedder):
    theirs = note(other_user, "Planning the paris trip")
    assert api.get(f"/api/items/{theirs.id}/related/").status_code == 404
