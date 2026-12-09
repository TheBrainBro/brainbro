"""A connection limited to some collections, through the regular MCP tools."""

import json

import pytest
from django.test import Client

from apps.accounts.models import ApiToken
from apps.history.models import Revision
from apps.items.models import Collection, Item
from apps.mcp.tools import TOOLS


@pytest.fixture(autouse=True)
def no_previews(monkeypatch):
    # Link previews would go to the network.
    monkeypatch.setattr("apps.items.views.enqueue_preview", lambda item: None)


@pytest.fixture
def memory(user):
    return Collection.objects.create(owner=user, name="Hermes memory")


@pytest.fixture
def token(user, memory):
    return ApiToken.issue(user, "Hermes", collection_ids=[str(memory.id)])


@pytest.fixture
def send(token):
    key = token[1]
    client = Client()

    def send(method, **params):
        response = client.post(
            "/api/mcp/",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {key}",
        )
        assert response.status_code == 200
        return response.json()["result"]

    return send


@pytest.fixture
def call(send):
    def call(tool, /, **arguments):
        return send("tools/call", name=tool, arguments=arguments)

    return call


def structured(result):
    assert result["isError"] is False, result
    return result["structuredContent"]


def failure(result):
    assert result["isError"] is True, result
    return result["content"][0]["text"]


def note(owner, body, collection=None):
    item = Item.objects.create(
        owner=owner,
        kind=Item.Kind.NOTE,
        body=body,
        status=Item.Status.ORGANIZED if collection else Item.Status.INBOX,
    )
    if collection:
        item.collections.add(collection)
    return item


def test_tools_about_the_whole_account_are_hidden(send):
    listed = {tool["name"] for tool in send("tools/list")["tools"]}

    hidden = {name for name, tool in TOOLS.items() if tool.whole_account}
    assert "list_inbox" in hidden and "get_board" in hidden
    assert not listed & hidden
    assert {"search_items", "capture", "edit_note", "archive"} <= listed


def test_a_hidden_tool_says_why(call):
    assert "limited to some collections" in failure(call("list_inbox"))


def test_the_instructions_name_what_it_reaches(send, memory):
    instructions = send("initialize", protocolVersion="2025-11-25")["instructions"]

    assert "limited to some collections" in instructions
    assert str(memory.id) in instructions


def test_search_and_reads_only_find_what_it_reaches(call, user, memory):
    inside = note(user, "Coffee, black", memory)
    nested = Collection.objects.create(owner=user, name="Food", parent=memory)
    below = note(user, "Coffee beans from Ethiopia", nested)
    outside = note(
        user, "Coffee with the team", Collection.objects.create(owner=user, name="Work")
    )
    in_inbox = note(user, "Coffee grinder to buy")

    found = structured(call("search_items", query="coffee"))["items"]

    assert {item["id"] for item in found} == {str(inside.id), str(below.id)}
    for item in (outside, in_inbox):
        assert "can only reach 'Hermes memory'" in failure(
            call("get_item", id=str(item.id))
        )
    got = structured(call("get_items", ids=[str(inside.id), str(outside.id)]))
    assert got["missing"] == [str(outside.id)]


def test_collections_out_of_reach_are_not_there(call, user, memory):
    nested = Collection.objects.create(owner=user, name="Food", parent=memory)
    work = Collection.objects.create(owner=user, name="Work")

    listed = structured(call("list_collections"))["collections"]

    assert {c["id"] for c in listed} == {str(memory.id), str(nested.id)}
    assert "can only reach" in failure(
        call("list_collection_items", collection_id=str(work.id))
    )
    assert "can only reach" in failure(
        call("search_items", query="x", collection_id=str(work.id))
    )


def test_a_capture_goes_to_its_collection(call, user, memory):
    saved = structured(call("capture", text="Likes black coffee", kind="note"))

    item = Item.objects.get(id=saved["id"])
    assert list(item.collections.all()) == [memory]
    assert item.status == Item.Status.ORGANIZED


def test_with_several_collections_a_capture_says_which(call, user, memory, token):
    other = Collection.objects.create(owner=user, name="Projects")
    token[0].collection_ids = [str(memory.id), str(other.id)]
    token[0].save()

    assert "Give a collection_id" in failure(call("capture", text="A fact"))
    saved = structured(call("capture", text="A fact", collection_id=str(other.id)))
    assert list(Item.objects.get(id=saved["id"]).collections.all()) == [other]


def test_a_capture_can_t_go_out_of_reach(call, user):
    work = Collection.objects.create(owner=user, name="Work")

    assert "can only reach" in failure(
        call("capture", text="A fact", collection_id=str(work.id))
    )
    assert not Item.objects.filter(owner=user).exists()


def test_edit_organize_and_archive_within_reach_only(call, user, memory):
    inside = note(user, "Inside", memory)
    outside = note(user, "Outside")
    work = Collection.objects.create(owner=user, name="Work")

    structured(call("edit_note", id=str(inside.id), body="Changed"))
    assert "can only reach" in failure(
        call("edit_note", id=str(outside.id), body="Changed")
    )
    assert "can only reach" in failure(
        call("organize", item_ids=[str(inside.id)], collection_ids=[str(work.id)])
    )
    assert "can only reach" in failure(call("archive", item_ids=[str(outside.id)]))
    result = structured(call("archive", item_ids=[str(inside.id)]))
    assert result["archived_ids"] == [str(inside.id)]
    assert result["items"] == []
    inside.refresh_from_db()
    assert inside.status == Item.Status.ARCHIVED
    assert not inside.collections.exists()

    outside.refresh_from_db()
    assert outside.body == "Outside" and outside.status == Item.Status.INBOX


def test_new_collections_go_inside_its_reach(call, user, memory):
    assert "Give a parent_id" in failure(call("create_collection", name="Top"))

    made = structured(
        call("create_collection", name="People", parent_id=str(memory.id))
    )

    assert made["parent"] == str(memory.id)
    assert {c["id"] for c in structured(call("list_collections"))["collections"]} == {
        str(memory.id),
        made["id"],
    }


def test_revisions_out_of_reach_are_not_found(call, user):
    outside = note(user, "Outside")
    revision = Revision.objects.create(owner=user, item=outside, body="Outside")

    assert "No revision" in failure(call("get_revision", revision_id=str(revision.id)))


def test_a_deleted_collection_never_widens_the_reach(call, user, memory, token):
    note(user, "In the inbox")
    memory.delete()

    token[0].refresh_from_db()
    assert token[0].collection_ids is not None
    assert structured(call("search_items", query="inbox"))["items"] == []
    assert structured(call("list_collections"))["collections"] == []
    assert "were deleted" in failure(call("capture", text="A fact"))


def test_the_whole_account_is_the_default(user):
    token, _ = ApiToken.issue(user, "Claude")

    assert token.collection_ids is None and not token.limited
