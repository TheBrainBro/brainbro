import io
import json
from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client
from django.utils import timezone
from PIL import Image

from apps.accounts.models import ApiToken, OAuthClient, Permission
from apps.boards.models import Board
from apps.items.models import (
    Collection,
    FileIndex,
    Item,
    ItemPassage,
    NoteImage,
    TrashEntry,
)
from apps.items.safe_http import BlockedURL, Fetched, TransientFetchError
from apps.mcp.models import CAPTURE_KEY_LIFETIME, CaptureKey
from apps.mcp.tasks import delete_old_capture_keys
from apps.mcp.tools import MAX_TRANSCRIPT_CHARS, TOOLS, DeleteArguments
from apps.public.models import Redirect, Site
from apps.public.note_html import CONTAINERS
from apps.public.publishing import publish


@pytest.fixture(autouse=True)
def no_previews(monkeypatch):
    # Link previews would go to the network.
    monkeypatch.setattr("apps.items.views.enqueue_preview", lambda item: None)


@pytest.fixture
def key(user):
    return ApiToken.issue(user, "Claude")[1]


@pytest.fixture
def mcp(key):
    client = Client(enforce_csrf_checks=True)

    def send(message, **headers):
        return client.post(
            "/api/mcp/",
            json.dumps(message),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {key}",
            HTTP_ACCEPT="application/json, text/event-stream",
            **headers,
        )

    return send


@pytest.fixture
def call(mcp):
    """Calls a tool; returns its result."""

    def call(tool, /, **arguments):
        response = mcp(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        )
        assert response.status_code == 200
        return response.json()["result"]

    return call


def structured(result):
    assert result["isError"] is False, result
    assert json.loads(result["content"][0]["text"]) == result["structuredContent"]
    return result["structuredContent"]


def failure(result):
    assert result["isError"] is True
    return result["content"][0]["text"]


def note(owner, body, **fields):
    return Item.objects.create(owner=owner, kind=Item.Kind.NOTE, body=body, **fields)


# Transport


def test_initialize_agrees_on_the_client_s_version(mcp):
    response = mcp(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        }
    )

    result = response.json()["result"]
    assert response.json()["id"] == 1
    assert result["protocolVersion"] == "2025-06-18"
    assert result["capabilities"] == {"tools": {"listChanged": False}}
    assert result["serverInfo"]["name"] == "brainbro"


def test_initialize_offers_the_newest_version_otherwise(mcp):
    response = mcp(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "1999-01-01"},
        }
    )
    assert response.json()["result"]["protocolVersion"] == "2025-11-25"


def test_notifications_are_accepted_without_a_body(mcp):
    response = mcp({"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert response.status_code == 202
    assert response.content == b""


def test_ping(mcp):
    response = mcp({"jsonrpc": "2.0", "id": "a", "method": "ping"})
    assert response.json() == {"jsonrpc": "2.0", "id": "a", "result": {}}


def test_unknown_methods_are_an_error(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})
    assert response.json()["error"]["code"] == -32601


def test_unknown_tools_are_an_error(mcp):
    response = mcp(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "delete_everything", "arguments": {}},
        }
    )
    assert response.json()["error"]["code"] == -32602


def test_malformed_messages_are_refused(mcp, key):
    assert mcp([{"jsonrpc": "2.0", "id": 1, "method": "ping"}]).status_code == 400
    response = Client().post(
        "/api/mcp/",
        "{nope",
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {key}",
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == -32700


def test_an_unsupported_protocol_version_header_is_refused(mcp):
    response = mcp(
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        HTTP_MCP_PROTOCOL_VERSION="1999-01-01",
    )
    assert response.status_code == 400


def test_a_foreign_origin_is_refused(mcp):
    message = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    assert mcp(message, HTTP_ORIGIN="https://evil.example").status_code == 403
    assert mcp(message, HTTP_ORIGIN="http://testserver").status_code == 200


def test_there_is_no_stream_to_open(key):
    response = Client().get("/api/mcp/", HTTP_AUTHORIZATION=f"Bearer {key}")
    assert response.status_code == 405


@pytest.mark.django_db
def test_it_needs_a_token():
    response = Client().post(
        "/api/mcp/",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
        content_type="application/json",
    )
    assert response.status_code == 401
    # Where "Sign in to BrainBro" starts (see apps.accounts.oauth).
    assert response["WWW-Authenticate"] == (
        'Bearer resource_metadata="http://testserver/.well-known/'
        'oauth-protected-resource/api/mcp", scope="brainbro"'
    )


def test_the_session_is_not_enough(user):
    client = Client()
    client.force_login(user)
    response = client.post(
        "/api/mcp/",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
        content_type="application/json",
    )
    assert response.status_code == 401


def test_tools_are_listed_with_their_schemas(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    assert set(tools) == {
        "search_items",
        "get_item",
        "get_items",
        "list_inbox",
        "list_collections",
        "list_collection_items",
        "create_collection",
        "capture",
        "edit_note",
        "list_revisions",
        "get_revision",
        "organize",
        "archive",
        "delete",
        "list_boards",
        "get_board",
        "add_to_board",
        "create_board",
        "rename_board",
        "edit_board",
        "publish_note",
        "unpublish_note",
        "get_page",
        "update_page",
        "list_blogs",
        "create_blog",
        "update_blog",
        "verify_blog",
        "list_blog_posts",
        "set_redirects",
        "delete_redirects",
        "list_redirects",
        "import_file",
    }
    assert tools["capture"]["inputSchema"]["required"] == ["text"]
    # A URL or a file from the conversation.
    assert tools["import_file"]["inputSchema"]["required"] == []
    assert tools["get_item"]["annotations"]["readOnlyHint"] is True
    destructive = {
        name for name, tool in tools.items() if tool["annotations"]["destructiveHint"]
    }
    assert destructive == {"delete", "delete_redirects"}
    # Appending twice adds twice.
    assert tools["edit_note"]["annotations"]["idempotentHint"] is False


def test_the_instructions_say_how_to_use_brain(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize"})

    instructions = response.json()["result"]["instructions"]
    for advice in (
        "Search before capturing",
        "title",
        "partial edits",
        "inbox",
        "do not mention or reveal unrelated items",
        "only when the user asks for it or",
    ):
        assert advice in instructions


def test_the_instructions_describe_the_notes_markdown(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "initialize"})

    instructions = response.json()["result"]["instructions"]
    # Every box the app renders, so a new one gets written down too.
    for name in CONTAINERS:
        assert f'"::: {name}"' in instructions
    for syntax in (
        "[[Title]]",
        "[[Title#Heading|text]]",
        '"card")',
        '"embed")',
        "- [ ]",
        "==highlight==",
        "++inserted++",
        "~sub~",
        "^sup^",
        "[^1]",
        ":emoji:",
        "```python",
        "HTML is not rendered",
    ):
        assert syntax in instructions


def test_search_description_treats_semantic_matches_as_private_candidates(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    description = tools["search_items"]["description"]
    assert "loose candidates" in description
    assert "never mention unrelated results" in description


# Reading


def test_search_finds_the_owner_s_items_only(call, user, other_user):
    note(user, "Ideas about gardening")
    note(other_user, "Their gardening notes")

    found = structured(call("search_items", query="gardening"))["items"]

    assert [item["excerpt"] for item in found] == ["Ideas about gardening"]


def test_assistant_search_and_reads_exclude_sample_items(call, user):
    sample = note(user, "Starter gardening notes")
    sample.is_sample = True
    sample.save(update_fields=["is_sample"])

    assert structured(call("search_items", query="gardening"))["items"] == []
    result = call("get_item", id=str(sample.id))
    assert str(sample.id) in failure(result)


def test_assistant_lists_exclude_sample_collections_and_boards(call, user):
    from apps.boards.models import Board

    Collection.objects.create(owner=user, name="Starter collection", is_sample=True)
    Collection.objects.create(owner=user, name="My collection")
    Board.objects.create(owner=user, title="Starter board", is_sample=True)
    Board.objects.create(owner=user, title="My board")

    assert [c["name"] for c in structured(call("list_collections"))["collections"]] == [
        "My collection"
    ]
    assert [b["title"] for b in structured(call("list_boards"))["boards"]] == [
        "My board"
    ]


def test_untitled_notes_are_named_after_their_body(call, user):
    Item.objects.create(owner=user, kind="note", body="# Garden plan\nbeds")
    Item.objects.create(owner=user, kind="note", title="Seeds", body="# Garden")

    found = structured(call("search_items", query="garden"))["items"]

    assert sorted(item["title"] for item in found) == ["Garden plan", "Seeds"]


def test_search_results_carry_a_score(call, user):
    note(user, "garden tomato plan")
    note(user, "garden layout")

    found = structured(call("search_items", query="garden tomato"))["items"]

    assert [item["score"] for item in found][0] == 1.0
    assert 0.5 <= found[1]["score"] < 1.0


def test_search_within_a_collection_and_the_ones_inside_it(call, user):
    work = Collection.objects.create(owner=user, name="Work")
    clients = Collection.objects.create(owner=user, name="Clients", parent=work)
    home = Collection.objects.create(owner=user, name="Home")
    in_work, in_clients, in_home = (
        note(user, "garden for the office"),
        note(user, "garden for a client"),
        note(user, "garden at home"),
    )
    note(user, "garden in the inbox")
    in_work.collections.add(work)
    in_clients.collections.add(clients)
    in_home.collections.add(home)

    found = structured(
        call("search_items", query="garden", collection_id=str(work.id))
    )["items"]

    assert {item["id"] for item in found} == {str(in_work.id), str(in_clients.id)}


def test_search_in_someone_else_s_collection_is_not_found(call, other_user):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")

    message = failure(
        call("search_items", query="garden", collection_id=str(theirs.id))
    )

    assert "No collection" in message


def test_wrong_arguments_come_back_as_a_tool_error(call):
    assert "query" in failure(call("search_items"))


def test_get_item_returns_the_whole_note(call, user):
    item = note(user, "x" * 1000, title="Long")

    details = structured(call("get_item", id=str(item.id)))

    assert details["body"] == "x" * 1000
    # ISO 8601, as DjangoJSONEncoder writes it (milliseconds, UTC as Z).
    assert details["created_at"] == item.created_at.isoformat()[:23] + "Z"
    assert details["version"] == item.version


def test_someone_else_s_item_is_not_found(call, other_user):
    item = note(other_user, "secret")

    message = failure(call("get_item", id=str(item.id)))

    assert "No item" in message
    # And what to do about it.
    assert "search_items" in message


def test_get_several_items_at_once(call, user, other_user):
    first, second = note(user, "first"), note(user, "second")
    theirs = note(other_user, "theirs")
    ids = [str(second.id), str(theirs.id), str(first.id)]

    found = structured(call("get_items", ids=ids))

    assert [item["body"] for item in found["items"]] == ["second", "first"]
    assert found["missing"] == [str(theirs.id)]


def recording(owner, *passages, source=None):
    item = Item.objects.create(owner=owner, kind=Item.Kind.AUDIO, file="uploads/talk")
    FileIndex.objects.create(item=item, source=source or item.file.name)
    for position, (start, text) in enumerate(passages):
        ItemPassage.objects.create(
            item=item, position=position, text=text, start_seconds=start
        )
    return item


def test_get_item_returns_what_is_said_in_a_recording(call, user):
    item = recording(user, (75, "Welcome  to the\nshow."), (3725.5, "Goodbye."))

    details = structured(call("get_item", id=str(item.id)))

    assert details["transcript"] == "[1:15] Welcome to the show.\n[1:02:05] Goodbye."
    assert "transcript_truncated" not in details


def test_a_long_transcript_comes_back_cut(call, user):
    item = recording(user, (0, "word " * MAX_TRANSCRIPT_CHARS))

    details = structured(call("get_item", id=str(item.id)))

    assert len(details["transcript"]) == MAX_TRANSCRIPT_CHARS
    assert details["transcript_truncated"] is True


def test_a_transcript_of_a_replaced_file_is_left_out(call, user):
    item = recording(user, (0, "Old file."), source="uploads/older")

    details = structured(call("get_item", id=str(item.id)))

    assert "transcript" not in details


def test_get_items_returns_each_recording_s_transcript(call, user):
    first = recording(user, (0, "First."))
    second = recording(user, (5, "Second."))
    silent = recording(user)
    text = note(user, "A note")
    ids = [str(item.id) for item in (second, text, silent, first)]

    found = structured(call("get_items", ids=ids))["items"]

    assert [item.get("transcript") for item in found] == [
        "[0:05] Second.",
        None,
        None,
        "[0:00] First.",
    ]


def test_list_the_inbox(call, user):
    older, newer = note(user, "older"), note(user, "newer")
    note(user, "sorted", status=Item.Status.ORGANIZED)

    listed = structured(call("list_inbox"))
    page = structured(call("list_inbox", limit=1, offset=1))

    assert [item["excerpt"] for item in listed["items"]] == ["newer", "older"]
    assert listed["total"] == 2
    assert [item["id"] for item in page["items"]] == [str(older.id)]
    assert newer.status == Item.Status.INBOX


def test_collections_and_their_items(call, user, other_user):
    parent = Collection.objects.create(owner=user, name="Work", kind="area")
    child = Collection.objects.create(owner=user, name="Launch", parent=parent)
    Collection.objects.create(owner=other_user, name="Theirs")
    first = note(user, "first", status=Item.Status.ORGANIZED)
    second = note(user, "second", status=Item.Status.ORGANIZED)
    archived = note(user, "archived", status=Item.Status.ARCHIVED)
    child.items.add(first)
    child.items.add(second)
    child.items.add(archived)

    collections = structured(call("list_collections"))["collections"]
    listed = structured(call("list_collection_items", collection_id=str(child.id)))

    assert [(c["name"], c["parent"]) for c in collections] == [
        ("Launch", str(parent.id)),
        ("Work", None),
    ]
    # Last sorted in first, as the app shows it; archived items left it.
    assert [item["excerpt"] for item in listed["items"]] == ["second", "first"]
    assert listed["total"] == 2


def test_create_a_collection(call, user):
    parent = Collection.objects.create(owner=user, name="Travel", kind="area")

    created = structured(
        call(
            "create_collection",
            name="Japan trip",
            kind="project",
            parent_id=str(parent.id),
        )
    )

    collection = Collection.objects.get(owner=user, name="Japan trip")
    assert (collection.kind, collection.parent) == ("project", parent)
    assert created == {
        "id": str(collection.id),
        "name": "Japan trip",
        "kind": "project",
        "parent": str(parent.id),
        "item_count": 0,
    }


def test_a_collection_name_is_used_once(call, user):
    existing = Collection.objects.create(owner=user, name="Reading")

    message = failure(call("create_collection", name="reading"))

    assert str(existing.id) in message
    assert Collection.objects.count() == 1


def test_a_collection_name_can_repeat_in_another_place(call, user):
    existing = Collection.objects.create(owner=user, name="Reading")
    blog = Collection.objects.create(owner=user, name="Blog")

    created = structured(
        call("create_collection", name="Reading", parent_id=str(blog.id))
    )

    assert created["id"] != str(existing.id)
    assert created["parent"] == str(blog.id)


def test_a_collection_can_t_go_in_someone_else_s(call, other_user):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")

    result = call("create_collection", name="Mine", parent_id=str(theirs.id))

    assert "list_collections" in failure(result)


# Writing


def test_capture_a_note(call, user):
    created = structured(call("capture", text="# Plan\n\nsteps", kind="note"))

    item = Item.objects.get(owner=user)
    assert (item.kind, item.status, item.body) == ("note", "inbox", "# Plan\n\nsteps")
    assert created["id"] == str(item.id)


def test_capture_a_link_into_a_collection(call, user):
    collection = Collection.objects.create(owner=user, name="Reading")

    call("capture", text="https://example.com/a", collection_id=str(collection.id))

    item = Item.objects.get(owner=user)
    assert (item.kind, item.url, item.status) == (
        "link",
        "https://example.com/a",
        "organized",
    )
    assert list(item.collections.all()) == [collection]


def test_capture_a_note_with_a_title(call, user):
    created = structured(call("capture", text="3 eggs", title="Pasta dough"))

    assert Item.objects.get(owner=user).title == "Pasta dough"
    assert created["title"] == "Pasta dough"


def test_a_url_can_be_kept_as_a_note(call, user):
    call("capture", text="https://example.com", kind="note")
    assert Item.objects.get(owner=user).kind == Item.Kind.NOTE


def test_a_link_must_be_a_url(call, user):
    assert "URL" in failure(call("capture", text="not a url", kind="link"))
    assert not Item.objects.exists()


def test_capture_into_someone_else_s_collection_fails(call, other_user):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")

    result = call("capture", text="hi", collection_id=str(theirs.id))

    assert "No collection" in failure(result)
    assert not Item.objects.exists()


def capture_as(key, **arguments):
    """`capture` through the connection with this key, from another client."""
    response = Client().post(
        "/api/mcp/",
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "capture", "arguments": arguments},
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {key}",
    )
    return response.json()["result"]


def test_a_retried_capture_returns_the_first_item(call, user):
    first = structured(call("capture", text="Met Ana", idempotency_key="turn-1"))
    again = structured(call("capture", text="Met Ana", idempotency_key="turn-1"))

    item = Item.objects.get(owner=user)
    assert first["id"] == again["id"] == str(item.id)
    assert "replayed" not in first
    assert again["replayed"] is True


def test_the_key_names_the_write_whatever_the_text(call, user):
    call("capture", text="first", idempotency_key="k")
    again = structured(call("capture", text="second", idempotency_key="k"))

    assert again["body"] == "first"
    assert Item.objects.filter(owner=user).count() == 1


def test_different_keys_capture_twice(call, user):
    call("capture", text="same", idempotency_key="a")
    call("capture", text="same", idempotency_key="b")
    call("capture", text="same")

    assert Item.objects.filter(owner=user).count() == 3


def test_capture_keys_are_per_connection(call, user):
    other_key = ApiToken.issue(user, "Hermes")[1]

    mine = structured(call("capture", text="mine", idempotency_key="k"))
    theirs = structured(capture_as(other_key, text="theirs", idempotency_key="k"))

    assert mine["id"] != theirs["id"]
    assert "replayed" not in theirs
    assert Item.objects.filter(owner=user).count() == 2


def test_a_retry_returns_the_item_as_it_is_now(call, user):
    created = structured(call("capture", text="draft", idempotency_key="k"))
    item = Item.objects.get(id=created["id"])
    item.body = "edited in the app"
    item.status = Item.Status.ARCHIVED
    item.save()

    again = structured(call("capture", text="draft", idempotency_key="k"))

    item.refresh_from_db()
    assert again["id"] == created["id"]
    assert (again["body"], again["status"]) == ("edited in the app", "archived")
    # The retry changes nothing: still archived, still the user's text.
    assert (item.body, item.status) == ("edited in the app", "archived")


def test_a_key_is_forgotten_after_24_hours(call, user):
    first = structured(call("capture", text="old", idempotency_key="k"))
    CaptureKey.objects.update(
        created_at=timezone.now() - CAPTURE_KEY_LIFETIME - timedelta(minutes=1)
    )

    again = structured(call("capture", text="new", idempotency_key="k"))

    assert again["id"] != first["id"]
    assert "replayed" not in again
    assert CaptureKey.objects.get().item_id == Item.objects.get(body="new").id


def test_a_failed_capture_does_not_keep_its_key(call, user, other_user):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")

    result = call(
        "capture", text="hi", collection_id=str(theirs.id), idempotency_key="k"
    )
    assert "No collection" in failure(result)
    assert not CaptureKey.objects.exists()

    created = structured(call("capture", text="hi", idempotency_key="k"))
    assert "replayed" not in created
    assert Item.objects.filter(owner=user).count() == 1


def test_deleting_the_item_forgets_its_key(call, user):
    created = structured(call("capture", text="gone", idempotency_key="k"))
    Item.objects.filter(id=created["id"]).delete()

    again = structured(call("capture", text="back", idempotency_key="k"))

    assert again["id"] != created["id"]
    assert "replayed" not in again


def test_old_capture_keys_are_deleted(call, user):
    call("capture", text="old", idempotency_key="old")
    call("capture", text="new", idempotency_key="new")
    CaptureKey.objects.filter(key="old").update(
        created_at=timezone.now() - CAPTURE_KEY_LIFETIME - timedelta(minutes=1)
    )

    delete_old_capture_keys()

    assert list(CaptureKey.objects.values_list("key", flat=True)) == ["new"]
    # The items stay: only the keys are forgotten.
    assert Item.objects.filter(owner=user).count() == 2


def test_an_idempotency_key_can_t_be_blank_or_too_long(call, user):
    assert "idempotency_key" in failure(call("capture", text="hi", idempotency_key=""))
    assert "idempotency_key" in failure(
        call("capture", text="hi", idempotency_key="k" * 256)
    )
    assert not Item.objects.exists()


def test_edit_a_note(call, user):
    item = note(user, "old", title="Old")

    edited = structured(
        call("edit_note", id=str(item.id), body="new\n", version=item.version)
    )

    item.refresh_from_db()
    assert (item.title, item.body) == ("Old", "new\n")
    assert edited["version"] == item.version


def test_an_edit_on_a_stale_version_is_refused(call, user):
    item = note(user, "old")
    stale = item.version
    item.body = "edited in the app"
    item.save()

    result = call("edit_note", id=str(item.id), body="mine", version=stale)

    assert "changed since" in failure(result)
    item.refresh_from_db()
    assert item.body == "edited in the app"


def test_append_and_prepend(call, user):
    item = note(user, "- one")

    edited = structured(
        call("edit_note", id=str(item.id), prepend="# List", append="- two")
    )

    item.refresh_from_db()
    assert item.body == "# List\n- one\n- two"
    assert edited["version"] == item.version


def test_append_to_an_empty_note(call, user):
    item = note(user, "")
    call("edit_note", id=str(item.id), append="first")
    item.refresh_from_db()
    assert item.body == "first"


def test_replace_parts_of_a_note(call, user):
    item = note(user, "- [ ] flights\n- [ ] hotel\n")

    call(
        "edit_note",
        id=str(item.id),
        version=item.version,
        replace=[
            {"old_text": "- [ ] flights", "new_text": "- [x] flights"},
            {"old_text": "- [ ] hotel", "new_text": "- [x] hotel"},
        ],
    )

    item.refresh_from_db()
    assert item.body == "- [x] flights\n- [x] hotel\n"


def test_replacements_are_all_or_none(call, user):
    item = note(user, "a b a")

    missing = failure(
        call(
            "edit_note",
            id=str(item.id),
            replace=[
                {"old_text": "b", "new_text": "c"},
                {"old_text": "zzz", "new_text": "y"},
            ],
        )
    )
    twice = failure(
        call("edit_note", id=str(item.id), replace=[{"old_text": "a", "new_text": "x"}])
    )

    assert "replace[1]: old_text appears 0 times" in missing
    assert "appears 2 times" in twice
    item.refresh_from_db()
    assert item.body == "a b a"


def test_a_whole_body_goes_alone(call, user):
    item = note(user, "old")

    message = failure(call("edit_note", id=str(item.id), body="new", append="more"))

    assert "body replaces the whole note" in message
    item.refresh_from_db()
    assert item.body == "old"


def test_only_notes_are_edited(call, user):
    link = Item.objects.create(owner=user, kind=Item.Kind.LINK, url="https://a.b")
    assert "Only notes" in failure(call("edit_note", id=str(link.id), title="x"))


def test_organize_and_archive(call, user):
    collection = Collection.objects.create(owner=user, name="Ideas")
    first, second = note(user, "one"), note(user, "two")
    ids = [str(first.id), str(second.id)]

    call("organize", item_ids=ids, collection_ids=[str(collection.id)])

    assert set(collection.items.values_list("status", flat=True)) == {"organized"}
    assert collection.items.count() == 2

    archived = structured(call("archive", item_ids=[str(first.id)]))

    assert archived == {"archived": [str(first.id)]}
    first.refresh_from_db()
    assert first.status == Item.Status.ARCHIVED
    assert not first.collections.exists()


def test_someone_else_s_items_are_left_alone(call, user, other_user):
    theirs = note(other_user, "theirs")

    assert "No item" in failure(call("archive", item_ids=[str(theirs.id)]))
    assert "No item" in failure(call("delete", item_ids=[str(theirs.id)]))

    theirs.refresh_from_db()
    assert theirs.status == Item.Status.INBOX


def test_delete_moves_items_to_the_trash(call, user):
    first, second, kept = note(user, "one"), note(user, "two"), note(user, "kept")
    ids = [str(first.id), str(second.id)]

    assert structured(call("delete", item_ids=ids)) == {"deleted": ids}

    assert list(Item.objects.filter(owner=user)) == [kept]
    assert TrashEntry.objects.filter(owner=user).count() == 2


def test_what_is_deleted_can_be_restored(call, user, api):
    item = note(user, "Remember this")
    call("delete", item_ids=[str(item.id)])
    entry = TrashEntry.objects.get(owner=user)

    response = api.post(f"/api/trash/{entry.id}/restore/")

    assert response.status_code == 200
    assert Item.objects.get(id=item.id).body == "Remember this"


def test_deleting_twice_says_it_is_gone(call, user):
    item = note(user, "once")
    call("delete", item_ids=[str(item.id)])

    assert "No item" in failure(call("delete", item_ids=[str(item.id)]))


def test_what_an_assistant_writes_is_marked_as_its(call, user):
    created = structured(call("capture", text="An idea", kind="note"))
    assert (created["created_by"], created["created_via"]) == ("Claude", "mcp")
    assert "edited_by" not in created

    mine = note(user, "Mine")
    edited = structured(call("edit_note", id=str(mine.id), append="More"))

    assert (edited["created_by"], edited["created_via"]) == ("user", "unknown")
    assert edited["edited_by"] == "Claude"
    mine.refresh_from_db()
    assert (mine.edited_by, mine.edited_via) == ("Claude", "mcp")


def test_an_edit_that_changes_nothing_is_not_one(call, user):
    mine = note(user, "Mine")

    edited = structured(call("edit_note", id=str(mine.id), body="Mine"))

    assert "edited_by" not in edited


# History


def test_list_a_notes_revisions(call, user, other_user):
    item = note(user, "mine")
    call("edit_note", id=str(item.id), append="Claude's line")
    note(other_user, "theirs")

    result = structured(call("list_revisions", id=str(item.id)))

    assert result["total"] == 2
    [claude, mine] = result["revisions"]
    assert (claude["by"], claude["via"]) == ("Claude", "mcp")
    assert (mine["by"], mine["via"]) == ("user", "unknown")
    assert "body" not in claude


def test_get_a_revision(call, user):
    item = note(user, "first")
    call("edit_note", id=str(item.id), body="second")
    first = structured(call("list_revisions", id=str(item.id)))["revisions"][-1]

    revision = structured(call("get_revision", revision_id=first["id"]))

    assert (revision["body"], revision["note_id"]) == ("first", str(item.id))


def test_untitled_revisions_are_named_after_their_own_text(call, user):
    item = note(user, "# First\nmore")
    call("edit_note", id=str(item.id), body="Second\nmore")

    revisions = structured(call("list_revisions", id=str(item.id)))["revisions"]
    revision = structured(call("get_revision", revision_id=revisions[-1]["id"]))

    assert [each["title"] for each in revisions] == ["Second", "First"]
    assert revision["title"] == "First"


def test_a_revision_keeps_its_saved_title(call, user):
    item = note(user, "Text", title="Saved")

    [revision] = structured(call("list_revisions", id=str(item.id)))["revisions"]

    assert revision["title"] == "Saved"


def test_revisions_are_of_your_notes(call, user, other_user):
    theirs = note(other_user, "theirs")
    link = Item.objects.create(owner=user, kind=Item.Kind.LINK, url="https://x.org")
    board = Board.objects.create(owner=user, title="Ideas")

    assert "No item" in failure(call("list_revisions", id=str(theirs.id)))
    assert "Only notes" in failure(call("list_revisions", id=str(link.id)))
    revision = theirs.revisions.get()
    assert "No revision" in failure(call("get_revision", revision_id=str(revision.id)))
    board_revision = board.revisions.get()
    result = call("get_revision", revision_id=str(board_revision.id))
    assert "No revision" in failure(result)


# Boards


def item_node(node_id, item, x, y, parent=None):
    return {
        "id": node_id,
        "type": "item",
        "item": str(item.id),
        "x": x,
        "y": y,
        "w": 280,
        "h": None,
        "parent": parent,
    }


def test_list_boards(call, user, other_user):
    board = Board.objects.create(owner=user, title="Ideas")
    board.items.add(note(user, "on it"))
    Board.objects.create(owner=other_user, title="Theirs")

    boards = structured(call("list_boards"))["boards"]

    assert [(b["title"], b["item_count"]) for b in boards] == [("Ideas", 1)]


def test_get_a_board_in_space(call, user):
    lower, upper, framed = note(user, "lower"), note(user, "upper"), note(user, "in")
    board = Board.objects.create(owner=user, title="Plan")
    board.layout = {
        **board.layout,
        "groups": [
            {
                "id": "g",
                "x": 1000,
                "y": 0,
                "w": 400,
                "h": 400,
                "parent": None,
                "title": "Later",
                "color": "",
            }
        ],
        "nodes": [
            item_node("a", lower, 0, 500),
            item_node("b", upper, 0, 0),
            item_node("c", framed, 10, 200, parent="g"),
            {
                "id": "s",
                "type": "sticky",
                "x": 0,
                "y": 300,
                "w": None,
                "h": None,
                "parent": None,
                "text": "Remember",
                "color": "",
            },
        ],
    }
    board.layout["edges"] = [
        {
            "id": "e",
            "source": "b",
            "target": "g",
            "label": "then",
            "arrow": "end",
            "stroke": "dashed",
            "color": "",
        }
    ]
    board.save()
    board.items.set([lower, upper, framed])

    seen = structured(call("get_board", board_id=str(board.id)))

    assert seen["board"]["revision"] == board.revision
    # Reading order, with positions on the canvas: the group's added up.
    assert [
        (n["id"], n["type"], n["x"], n["y"], n["group"]) for n in seen["nodes"]
    ] == [
        ("b", "item", 0, 0, None),
        ("c", "item", 1010, 200, "g"),
        ("s", "sticky", 0, 300, None),
        ("a", "item", 0, 500, None),
    ]
    assert seen["nodes"][0]["item"]["excerpt"] == "upper"
    # Natural sizes filled in.
    assert (seen["nodes"][0]["w"], seen["nodes"][0]["h"]) == (280, 160)
    assert seen["nodes"][2]["text"] == "Remember"
    assert (seen["nodes"][2]["w"], seen["nodes"][2]["h"]) == (200, 200)
    assert seen["groups"] == [
        {
            "id": "g",
            "title": "Later",
            "color": "",
            "x": 1000,
            "y": 0,
            "w": 400,
            "h": 400,
            "group": None,
        }
    ]
    assert seen["edges"] == [
        {
            "id": "e",
            "source": "b",
            "target": "g",
            "label": "then",
            "arrow": "end",
            "stroke": "dashed",
            "color": "",
        }
    ]


def test_add_items_to_a_board(call, user):
    there, first, second = note(user, "there"), note(user, "first"), note(user, "2")
    board = Board.objects.create(owner=user, title="Plan")
    board.layout = {**board.layout, "nodes": [item_node("a", there, 500, 100)]}
    board.save()
    board.items.add(there)
    revision = board.revision
    ids = [str(first.id), str(there.id), str(second.id)]

    result = structured(call("add_to_board", board_id=str(board.id), item_ids=ids))

    assert result["added"] == [str(first.id), str(second.id)]
    assert result["already_there"] == [str(there.id)]
    board.refresh_from_db()
    assert board.revision == revision + 1
    assert set(board.items.all()) == {there, first, second}
    nodes = {node["item"]: node for node in board.layout["nodes"]}
    # Where it was, and the new ones apart from each other and from it.
    assert (nodes[str(there.id)]["x"], nodes[str(there.id)]["y"]) == (500, 100)
    corners = {(node["x"], node["y"]) for node in nodes.values()}
    assert len(corners) == 3
    first.refresh_from_db()
    assert first.status == Item.Status.ORGANIZED


def test_add_to_someone_else_s_board(call, user, other_user):
    theirs = Board.objects.create(owner=other_user, title="Theirs")
    item = note(user, "mine")

    result = call("add_to_board", board_id=str(theirs.id), item_ids=[str(item.id)])

    assert "list_boards" in failure(result)


def test_create_and_rename_a_board(call, user):
    made = structured(call("create_board", title="Trip"))

    board = Board.objects.get(id=made["id"])
    assert (board.owner, board.title, made["revision"]) == (user, "Trip", 1)

    renamed = structured(call("rename_board", board_id=made["id"], title="Japan"))

    board.refresh_from_db()
    assert renamed["title"] == board.title == "Japan"


def test_rename_someone_else_s_board(call, other_user):
    theirs = Board.objects.create(owner=other_user, title="Theirs")

    result = call("rename_board", board_id=str(theirs.id), title="Mine")

    assert "list_boards" in failure(result)
    theirs.refresh_from_db()
    assert theirs.title == "Theirs"


def test_lay_out_a_board(call, user):
    hotel = note(user, "hotel")
    board = Board.objects.create(owner=user, title="Trip")

    result = structured(
        call(
            "edit_board",
            board_id=str(board.id),
            revision=board.revision,
            changes=[
                {
                    "op": "add_group",
                    "id": "days",
                    "title": "Days",
                    "x": 100,
                    "y": 50,
                    "w": 700,
                    "h": 400,
                },
                {
                    "op": "add_sticky",
                    "id": "tokyo",
                    "text": "Tokyo",
                    "x": 140,
                    "y": 130,
                    "group": "days",
                    "color": "#eab308",
                },
                {
                    "op": "add_item",
                    "id": "hotel",
                    "item_id": str(hotel.id),
                    "x": 420,
                    "y": 130,
                    "group": "days",
                },
                {
                    "op": "add_edge",
                    "source": "tokyo",
                    "target": "hotel",
                    "label": "stay",
                    "arrow": "both",
                },
            ],
        )
    )

    board.refresh_from_db()
    assert result["board"]["revision"] == board.revision == 2
    assert result["ids"][:3] == ["days", "tokyo", "hotel"]
    nodes = {node["id"]: node for node in board.layout["nodes"]}
    # Stored relative to the group, as the canvas keeps them.
    assert (nodes["tokyo"]["x"], nodes["tokyo"]["y"]) == (40, 80)
    assert (nodes["hotel"]["parent"], nodes["hotel"]["item"]) == ("days", str(hotel.id))
    [edge] = board.layout["edges"]
    assert (edge["id"], edge["label"], edge["arrow"], edge["stroke"]) == (
        result["ids"][3],
        "stay",
        "both",
        "solid",
    )
    assert list(board.items.all()) == [hotel]
    hotel.refresh_from_db()
    assert hotel.status == Item.Status.ORGANIZED
    revision = board.revisions.order_by("-created_at").first()
    assert (revision.by, revision.via) == ("Claude", "mcp")

    # And read back as it was sent.
    seen = structured(call("get_board", board_id=str(board.id)))
    tokyo = next(node for node in seen["nodes"] if node["id"] == "tokyo")
    assert (tokyo["x"], tokyo["y"], tokyo["group"]) == (140, 130, "days")


def test_rearrange_a_board(call, user):
    kept, gone = note(user, "kept"), note(user, "gone")
    board = Board.objects.create(owner=user, title="Plan")
    board.layout = {
        **board.layout,
        "groups": [
            {
                "id": "g",
                "x": 1000,
                "y": 0,
                "w": 400,
                "h": 400,
                "parent": None,
                "title": "Later",
                "color": "",
            },
        ],
        "nodes": [
            item_node("a", kept, 10, 20, parent="g"),
            item_node("b", gone, 0, 0),
        ],
        "edges": [
            {
                "id": "e",
                "source": "a",
                "target": "b",
                "label": "",
                "arrow": "end",
                "stroke": "solid",
                "color": "",
            },
        ],
    }
    board.save()
    board.items.set([kept, gone])
    Item.objects.filter(id__in=[kept.id, gone.id]).update(status=Item.Status.ORGANIZED)

    structured(
        call(
            "edit_board",
            board_id=str(board.id),
            changes=[
                # The group's card goes along.
                {"op": "update", "id": "g", "x": 2000, "y": 100, "title": "Soon"},
                {"op": "remove", "id": "b"},
                {"op": "remove", "id": "g"},
            ],
        )
    )

    board.refresh_from_db()
    [node] = board.layout["nodes"]
    assert (node["id"], node["x"], node["y"], node["parent"]) == ("a", 2010, 120, None)
    assert board.layout["groups"] == board.layout["edges"] == []
    assert list(board.items.all()) == [kept]
    gone.refresh_from_db()
    # Off its only board, back to the inbox; still there.
    assert gone.status == Item.Status.INBOX


def test_editing_a_board_read_before_a_change_saves_nothing(call, user):
    board = Board.objects.create(owner=user, title="Plan")

    result = call(
        "edit_board",
        board_id=str(board.id),
        revision=board.revision + 1,
        changes=[{"op": "add_sticky", "text": "Hi"}],
    )

    assert "get_board" in failure(result)
    board.refresh_from_db()
    assert board.layout["nodes"] == []


def test_a_board_edit_is_all_or_nothing(call, user):
    board = Board.objects.create(owner=user, title="Plan")
    revision = board.revision

    result = call(
        "edit_board",
        board_id=str(board.id),
        changes=[
            {"op": "add_sticky", "id": "s", "text": "Hi", "x": 0, "y": 0},
            {"op": "add_edge", "source": "s", "target": "nowhere"},
        ],
    )

    message = failure(result)
    assert "changes[1].target" in message and "Nothing was saved" in message
    board.refresh_from_db()
    assert (board.revision, board.layout["nodes"]) == (revision, [])


def test_put_someone_else_s_item_on_a_board(call, user, other_user):
    board = Board.objects.create(owner=user, title="Plan")
    theirs = note(other_user, "theirs")

    result = call(
        "edit_board",
        board_id=str(board.id),
        changes=[{"op": "add_item", "item_id": str(theirs.id)}],
    )

    assert "search_items" in failure(result)
    assert not board.items.exists()


def test_edit_someone_else_s_board(call, other_user):
    theirs = Board.objects.create(owner=other_user, title="Theirs")

    result = call(
        "edit_board",
        board_id=str(theirs.id),
        changes=[{"op": "add_sticky", "text": "Hi"}],
    )

    assert "list_boards" in failure(result)


# Publishing


def test_items_say_whether_a_note_is_public_and_where(call, user):
    private = note(user, "Draft")
    public = publish(note(user, "Trip plan", title="Trip plan"))

    found = structured(call("get_items", ids=[str(private.id), str(public.id)]))
    draft, trip = found["items"]

    assert draft["published_at"] is None
    assert "public_url" not in draft
    assert trip["published_at"] is not None
    assert trip["public_url"].startswith("http://testserver/@")
    assert trip["public_url"].endswith("/trip-plan")
    search = structured(call("search_items", query="Trip plan"))["items"][0]
    assert search["public_url"] == trip["public_url"]


def test_publish_a_note(call, user):
    item = note(user, "Trip plan", title="Trip plan")

    result = structured(call("publish_note", id=str(item.id)))

    item.refresh_from_db()
    assert item.published_at is not None
    assert result["slug"] == "trip-plan"
    assert result["public_url"].endswith("/trip-plan")


def test_publish_a_note_unlisted(call, user):
    item = note(user, "Trip plan", title="Trip plan")

    result = structured(call("publish_note", id=str(item.id), listed=False))

    item.refresh_from_db()
    assert item.public_listed is False
    assert result["listed"] is False


def test_a_page_can_be_unlisted_and_listed_again(call, user):
    item = note(user, "Trip plan", title="Trip plan")
    call("publish_note", id=str(item.id))

    assert (
        structured(call("update_page", id=str(item.id), listed=False))["listed"]
        is False
    )
    assert (
        structured(call("update_page", id=str(item.id), listed=True))["listed"] is True
    )


def test_publish_a_note_at_a_slug(call, user):
    item = note(user, "Trip plan")

    result = structured(call("publish_note", id=str(item.id), slug="japan"))

    assert result["slug"] == "japan"
    assert result["public_url"].endswith("/japan")


def test_publish_a_note_at_a_slug_with_periods(call, user):
    item = note(user, "Chat")

    result = structured(call("publish_note", id=str(item.id), slug="chat-v1.2.1"))

    assert result["slug"] == "chat-v1.2.1"
    assert result["public_url"].endswith("/@author/chat-v1.2.1")


def test_a_slug_is_used_once_and_must_be_one(call, user):
    publish(note(user, "Other"), "japan")
    item = note(user, "Trip plan")

    assert "already has this address" in failure(
        call("publish_note", id=str(item.id), slug="japan")
    )
    assert "lowercase letters" in failure(
        call("publish_note", id=str(item.id), slug="Not a slug")
    )
    item.refresh_from_db()
    assert item.published_at is None


def test_only_notes_are_published(call, user):
    link = Item.objects.create(owner=user, kind=Item.Kind.LINK, url="https://a.com")

    assert "Only notes" in failure(call("publish_note", id=str(link.id)))


def test_someone_else_s_note_is_not_published(call, other_user):
    item = note(other_user, "Theirs")

    assert "No item" in failure(call("publish_note", id=str(item.id)))
    item.refresh_from_db()
    assert item.published_at is None


def test_unpublish_a_note(call, user):
    item = publish(note(user, "Trip plan"), "japan")

    result = structured(call("unpublish_note", id=str(item.id)))

    item.refresh_from_db()
    assert item.published_at is None
    assert item.public_slug == "japan"
    assert result["public_url"] is None


def test_publishing_says_it_makes_notes_public(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    assert "anyone" in tools["publish_note"]["description"]
    assert "never on your own" in tools["publish_note"]["description"]


# Page settings


def test_get_a_page(call, user):
    item = publish(note(user, "# Trip plan\nTen days in Japan."), "japan")

    page = structured(call("get_page", id=str(item.id)))

    assert page["slug"] == "japan"
    assert page["address"].startswith("http://testserver/@")
    assert page["address"].endswith("/")
    assert page["title"] == ""
    assert page["defaults"]["title"] == "Trip plan"
    assert page["preview"] == {
        "title": "Trip plan",
        "description": page["defaults"]["description"],
    }


def test_a_note_never_published_has_no_page(call, user):
    item = note(user, "Draft")

    assert "publish_note first" in failure(call("get_page", id=str(item.id)))
    assert "publish_note first" in failure(
        call("update_page", id=str(item.id), title="Draft")
    )


def test_update_a_page(call, user):
    item = publish(note(user, "Trip plan"), "japan")

    page = structured(
        call(
            "update_page",
            id=str(item.id),
            slug="japan-2026",
            title="Japan",
            description="Ten days.",
        )
    )

    item.refresh_from_db()
    assert item.public_slug == "japan-2026"
    assert item.public_title == "Japan"
    assert page["preview"]["description"] == "Ten days."
    assert page["public_url"].endswith("/japan-2026")


def test_a_page_update_needs_something_to_change(call, user):
    item = publish(note(user, "Trip plan"))

    assert "Send a slug" in failure(call("update_page", id=str(item.id)))


def test_a_page_can_t_take_another_note_s_slug(call, user):
    publish(note(user, "Other"), "japan")
    item = publish(note(user, "Trip plan"), "trip")

    assert "already has this address" in failure(
        call("update_page", id=str(item.id), slug="japan")
    )


# Blogs

BLOG = "blog.example.com"


@pytest.fixture
def dns(monkeypatch):
    """The TXT records public DNS answers with, by name."""
    records = {}
    monkeypatch.setattr(
        "apps.public.tasks.txt_values", lambda name: set(records.get(name, []))
    )
    return records


def test_list_blogs(call, user, other_user):
    writing = Collection.objects.create(owner=user, name="Writing")
    Collection.objects.create(owner=user, name="Travel", parent=writing)
    site = Site.objects.create(owner=user, hostname=BLOG, collection=writing)
    Site.objects.create(owner=other_user, hostname="theirs.example.com")

    blogs = structured(call("list_blogs"))["blogs"]

    assert len(blogs) == 1
    blog = blogs[0]
    assert blog["id"] == str(site.id)
    assert blog["domain"] == BLOG
    assert blog["url"] == f"https://{BLOG}/"
    assert blog["status"] == "unverified"
    assert blog["collection"] == {"id": str(writing.id), "name": "Writing"}
    assert blog["name"] == "Writing"
    assert blog["categories"][0]["name"] == "Travel"
    assert blog["categories"][0]["url"] == f"https://{BLOG}/c/travel"
    assert {"type": "CNAME", "name": BLOG, "value": "testserver"} in blog["records"]
    assert {
        "type": "TXT",
        "name": f"_brainbro.{BLOG}",
        "value": f"brainbro-site-verification={site.token}",
    } in blog["records"]


def test_create_a_blog(call, user):
    writing = Collection.objects.create(owner=user, name="Writing")

    blog = structured(
        call(
            "create_blog",
            domain="Blog.Example.com",
            collection_id=str(writing.id),
            title="Field notes",
            links=[{"name": "GitHub", "url": "https://github.com/someone"}],
            powered_by=False,
            author="BrainBro",
            author_url="https://brainbro.app/",
            show_author=False,
        )
    )

    site = Site.objects.get()
    assert site.owner == user
    assert site.hostname == BLOG
    assert site.collection == writing
    assert site.powered_by is False
    assert site.author == "BrainBro"
    assert site.author_url == "https://brainbro.app/"
    assert blog["author_url"] == "https://brainbro.app/"
    assert site.show_author is False
    assert site.links == [{"name": "GitHub", "url": "https://github.com/someone"}]
    assert blog["status"] == "unverified"
    assert blog["name"] == "Field notes"


def test_a_blog_is_checked_as_in_the_app(call, user, other_user):
    Site.objects.create(owner=other_user, hostname=BLOG, status=Site.Status.VERIFIED)

    assert "domain: Another blog" in failure(call("create_blog", domain=BLOG))
    assert "domain: Enter a domain" in failure(call("create_blog", domain="nope"))
    assert "url" in failure(
        call(
            "create_blog",
            domain="other.example.com",
            links=[{"name": "Bad", "url": "javascript:alert(1)"}],
        )
    )
    assert not Site.objects.filter(owner=user).exists()


def test_a_blog_can_t_show_someone_else_s_collection(call, user, other_user):
    theirs = Collection.objects.create(owner=other_user, name="Theirs")

    assert "No collection" in failure(
        call("create_blog", domain=BLOG, collection_id=str(theirs.id))
    )
    assert not Site.objects.exists()


def test_update_a_blog(call, user):
    site = Site.objects.create(
        owner=user, hostname=BLOG, status=Site.Status.VERIFIED, title="Old"
    )

    blog = structured(call("update_blog", id=str(site.id), description="Notes."))

    site.refresh_from_db()
    assert site.description == "Notes."
    assert site.title == "Old"
    assert site.status == Site.Status.VERIFIED
    assert blog["description"] == "Notes."


def test_a_verified_blog_s_new_domain_stays_pending(call, user):
    site = Site.objects.create(owner=user, hostname=BLOG, status=Site.Status.VERIFIED)

    blog = structured(call("update_blog", id=str(site.id), domain="new.example.com"))

    assert blog["domain"] == BLOG
    assert blog["status"] == "verified"
    assert blog["pending_domain"] == "new.example.com"
    assert blog["pending_status"] == "unverified"


def test_a_blog_not_moving_has_no_pending_domain(call, user):
    site = Site.objects.create(owner=user, hostname=BLOG, status=Site.Status.VERIFIED)

    blog = structured(call("update_blog", id=str(site.id), title="Mine"))

    assert blog["pending_domain"] is None
    assert blog["pending_status"] is None


def test_verifying_a_pending_domain_moves_the_blog(call, user, dns):
    site = Site.objects.create(
        owner=user,
        hostname=BLOG,
        status=Site.Status.VERIFIED,
        pending_hostname="new.example.com",
    )
    dns["_brainbro.new.example.com"] = [f"brainbro-site-verification={site.token}"]

    blog = structured(call("verify_blog", id=str(site.id)))

    assert blog["domain"] == "new.example.com"
    assert blog["status"] == "verified"
    assert blog["pending_domain"] is None


def test_someone_else_s_blog_is_out_of_reach(call, other_user, dns):
    site = Site.objects.create(owner=other_user, hostname=BLOG)

    assert "No blog" in failure(call("update_blog", id=str(site.id), title="Mine"))
    assert "No blog" in failure(call("verify_blog", id=str(site.id)))
    site.refresh_from_db()
    assert site.title == ""
    assert site.status == Site.Status.UNVERIFIED


def test_verify_a_blog(call, user, dns):
    site = Site.objects.create(owner=user, hostname=BLOG)
    dns[f"_brainbro.{BLOG}"] = [f"brainbro-site-verification={site.token}"]

    # The worker runs at once in tests.
    blog = structured(call("verify_blog", id=str(site.id)))

    assert blog["status"] == "verified"
    assert blog["verified_at"] is not None


def test_a_blog_without_its_record_fails_to_verify(call, user, dns):
    site = Site.objects.create(owner=user, hostname=BLOG)

    assert structured(call("verify_blog", id=str(site.id)))["status"] == "failed"


def test_a_note_on_a_blog_lives_there(call, user):
    writing = Collection.objects.create(owner=user, name="Writing")
    Site.objects.create(
        owner=user, hostname=BLOG, collection=writing, status=Site.Status.VERIFIED
    )
    item = note(user, "Trip plan")
    item.collections.add(writing)

    result = structured(call("publish_note", id=str(item.id), slug="trip"))

    assert result["public_url"] == f"https://{BLOG}/trip"


def test_no_tool_deletes_a_blog(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    names = {tool["name"] for tool in response.json()["result"]["tools"]}
    # `delete` takes items, and `delete_redirects` a blog's paths: never a blog.
    others = names - {"delete", "delete_redirects"}
    assert not any("delete" in name or "remove" in name for name in others)
    assert TOOLS["delete"].arguments is DeleteArguments
    assert set(TOOLS["delete_redirects"].arguments().fields) == {"id", "paths"}


# Moving a blog in


ORIGINAL = "2021-05-03T10:00:00Z"
ORIGINAL_DATE = datetime(2021, 5, 3, 10, tzinfo=UTC)


def test_publish_a_note_with_its_original_date(call, user):
    item = note(user, "Trip plan", title="Trip plan")

    result = structured(call("publish_note", id=str(item.id), published_at=ORIGINAL))

    item.refresh_from_db()
    assert item.published_at == ORIGINAL_DATE
    assert result["published_at"] == "2021-05-03T10:00:00Z"
    # The note itself is still from when it was made.
    assert item.created_at > ORIGINAL_DATE


def test_publishing_again_keeps_the_date(call, user):
    item = note(user, "Trip plan")
    publish(item, published_at=ORIGINAL_DATE)

    structured(call("publish_note", id=str(item.id)))

    item.refresh_from_db()
    assert item.published_at == ORIGINAL_DATE


def test_change_a_published_note_s_date(call, user):
    item = note(user, "Trip plan")
    publish(item)

    page = structured(call("update_page", id=str(item.id), published_at=ORIGINAL))

    item.refresh_from_db()
    assert item.published_at == ORIGINAL_DATE
    assert page["published_at"] == "2021-05-03T10:00:00Z"


def test_a_date_doesn_t_publish_a_private_note(call, user):
    item = note(user, "Trip plan")
    publish(item)
    item.published_at = None
    item.save()

    assert "private" in failure(
        call("update_page", id=str(item.id), published_at=ORIGINAL)
    )
    item.refresh_from_db()
    assert item.published_at is None


def test_a_date_can_t_be_in_the_future(call, user):
    item = note(user, "Trip plan")
    tomorrow = (timezone.now() + timedelta(days=1)).isoformat()

    assert "future" in failure(
        call("publish_note", id=str(item.id), published_at=tomorrow)
    )
    item.refresh_from_db()
    assert item.published_at is None


@pytest.fixture
def blog(user):
    writing = Collection.objects.create(owner=user, name="Writing")
    travel = Collection.objects.create(owner=user, name="Travel", parent=writing)
    site = Site.objects.create(owner=user, hostname=BLOG, collection=writing)
    site.travel = travel
    return site


def test_list_a_blog_s_posts(call, user, other_user, blog):
    old = note(user, "Vienna", title="Vienna")
    old.collections.add(blog.travel)
    publish(old, "viaje-a-viena", ORIGINAL_DATE)
    new = note(user, "Lisbon", title="Lisbon")
    new.collections.add(blog.collection)
    publish(new, "lisbon")
    draft = note(user, "Porto", title="Porto")
    draft.collections.add(blog.collection)
    # Not filed on the blog.
    publish(note(user, "Elsewhere"))

    result = structured(call("list_blog_posts", id=str(blog.id)))

    assert result["total"] == 3
    posts = result["posts"]
    assert [post["id"] for post in posts] == [str(new.id), str(old.id), str(draft.id)]
    assert posts[1] == {
        **posts[1],
        "title": "Vienna",
        "slug": "viaje-a-viena",
        "status": "published",
        "published_at": "2021-05-03T10:00:00Z",
        # Its address once the blog serves; until then, the user's page.
        "url": f"https://{BLOG}/viaje-a-viena",
    }
    assert posts[1]["public_url"].endswith("/viaje-a-viena")
    assert posts[2]["status"] == "draft"
    assert posts[2]["url"] is None
    assert posts[2]["public_url"] is None


def test_blog_posts_come_in_pages(call, user, blog):
    for number in range(3):
        item = note(user, f"Post {number}")
        item.collections.add(blog.collection)

    result = structured(call("list_blog_posts", id=str(blog.id), limit=2, offset=2))

    assert result["total"] == 3
    assert len(result["posts"]) == 1


def test_someone_else_s_blog_posts_are_out_of_reach(call, other_user):
    site = Site.objects.create(owner=other_user, hostname="theirs.example.com")

    assert "No blog" in failure(call("list_blog_posts", id=str(site.id)))
    assert "No blog" in failure(call("list_redirects", id=str(site.id)))
    assert "No blog" in failure(
        call(
            "set_redirects",
            id=str(site.id),
            redirects=[{"from_path": "/a", "to": "/b"}],
        )
    )
    assert not Redirect.objects.exists()
    Redirect.objects.create(owner=other_user, site=site, path="/a", target="/b")
    assert "No blog" in failure(call("delete_redirects", id=str(site.id), paths=["/a"]))
    assert Redirect.objects.count() == 1


def test_set_and_list_redirects(call, user, blog):
    result = structured(
        call(
            "set_redirects",
            id=str(blog.id),
            redirects=[
                {"from_path": "/mi-viaje", "to": "/viaje-a-viena"},
                {"from_path": f"https://{BLOG}/Caf%C3%A9/?ref=x", "to": "/cafe"},
            ],
        )
    )

    assert {(r["from_path"], r["to"]) for r in result["redirects"]} == {
        ("/mi-viaje", "/viaje-a-viena"),
        ("/Café", "/cafe"),
    }
    # The same path again points elsewhere.
    structured(
        call(
            "set_redirects",
            id=str(blog.id),
            redirects=[{"from_path": "/mi-viaje/", "to": "https://example.com/a"}],
        )
    )
    listed = structured(call("list_redirects", id=str(blog.id)))
    assert listed["total"] == 2
    assert {"from_path": "/mi-viaje", "to": "https://example.com/a"}.items() <= {
        r["from_path"]: r for r in listed["redirects"]
    }["/mi-viaje"].items()


@pytest.mark.parametrize(
    ("pair", "error"),
    [
        ({"from_path": "/", "to": "/a"}, "blog's own"),
        ({"from_path": "/rss", "to": "/a"}, "blog's own"),
        ({"from_path": "/c/travel", "to": "/a"}, "blog's own"),
        ({"from_path": "/api/public/notes", "to": "/a"}, "blog's own"),
        ({"from_path": "/a", "to": "a"}, "isn't a path"),
        ({"from_path": "/a", "to": "//evil.example.com"}, "isn't a path"),
        ({"from_path": "/a", "to": "javascript:alert(1)"}, "isn't a path"),
        ({"from_path": "/a/", "to": "/a"}, "itself"),
    ],
)
def test_what_can_t_redirect(call, blog, pair, error):
    result = call(
        "set_redirects",
        id=str(blog.id),
        redirects=[{"from_path": "/fine", "to": "/ok"}, pair],
    )

    assert error in failure(result)
    # All or none.
    assert not Redirect.objects.exists()


def test_a_published_post_s_address_can_t_redirect(call, user, blog):
    item = note(user, "Vienna")
    item.collections.add(blog.travel)
    publish(item, "viaje-a-viena")

    assert "published post lives" in failure(
        call(
            "set_redirects",
            id=str(blog.id),
            redirects=[{"from_path": "/viaje-a-viena", "to": "/other"}],
        )
    )


def test_delete_redirects(call, user, blog):
    for path in ("/a", "/b", "/Café", "/keep"):
        Redirect.objects.create(owner=user, site=blog, path=path, target="/new")

    result = structured(
        call(
            "delete_redirects",
            id=str(blog.id),
            paths=["/a/", f"https://{BLOG}/Caf%C3%A9?ref=x", "/missing", "/a"],
        )
    )

    assert result["deleted"] == ["/a", "/Café"]
    assert result["not_found"] == ["/missing"]
    assert set(Redirect.objects.values_list("path", flat=True)) == {"/b", "/keep"}
    # Again, safely: nothing left to delete there.
    again = structured(call("delete_redirects", id=str(blog.id), paths=["/a", "/b"]))
    assert again["deleted"] == ["/b"]
    assert again["not_found"] == ["/a"]
    assert list(Redirect.objects.values_list("path", flat=True)) == ["/keep"]


def test_delete_redirects_is_all_or_none(call, user, blog):
    Redirect.objects.create(owner=user, site=blog, path="/a", target="/new")

    result = call("delete_redirects", id=str(blog.id), paths=["/a", "/" + "x" * 2048])

    assert failure(result)
    assert Redirect.objects.count() == 1


PNG = "https://teletype.example/files/photo.png"


def png():
    data = io.BytesIO()
    Image.new("RGB", (4, 3), "red").save(data, "PNG")
    return data.getvalue()


@pytest.fixture
def web(monkeypatch, settings, tmp_path):
    """What each URL answers with: bytes, or an exception to raise."""
    settings.MEDIA_ROOT = tmp_path / "media"
    answers = {}
    asked = []

    def fetch(url, **options):
        asked.append(url)
        answer = answers[url]
        if isinstance(answer, Exception):
            raise answer
        return Fetched(url=url, content_type="", charset=None, content=answer)

    monkeypatch.setattr("apps.mcp.tools.fetch", fetch)
    answers["asked"] = asked
    return answers


def test_import_an_image(call, user, web):
    web[PNG] = png()

    result = structured(call("import_file", url=PNG))

    image = NoteImage.objects.get()
    assert image.owner == user
    assert image.source == NoteImage.Source.PASTED
    assert result["src"] == f"attachments/{image.id}.png"
    assert result["markdown"] == f"![](attachments/{image.id}.png)"
    assert (result["width"], result["height"]) == (4, 3)
    assert image.original.read() == web[PNG]
    # Unused until a note links it.
    assert image.note is None
    assert image.unused_since is not None


def test_an_image_that_doesnt_fit_is_not_imported(call, settings, web):
    settings.STORAGE_QUOTA = 0
    web[PNG] = png()

    text = failure(call("import_file", url=PNG))

    assert text.startswith("Not enough storage left")
    assert text.endswith("Nothing was saved.")
    assert not NoteImage.objects.exists()


def test_a_note_that_links_an_imported_image_keeps_it(call, user, web):
    web[PNG] = png()
    src = structured(call("import_file", url=PNG))["src"]

    item = structured(call("capture", text=f"Vienna\n\n![Ring]({src})"))

    image = NoteImage.objects.get()
    assert str(image.note_id) == item["id"]
    assert image.unused_since is None


def test_the_same_url_twice_is_one_image(call, user, web):
    web[PNG] = png()

    first = structured(call("import_file", url=PNG))
    again = structured(call("import_file", url=PNG))

    assert first["src"] == again["src"]
    assert web["asked"] == [PNG]


def test_an_image_a_note_uses_is_downloaded_again(call, user, web):
    web[PNG] = png()
    src = structured(call("import_file", url=PNG))["src"]
    call("capture", text=f"![]({src})")

    again = structured(call("import_file", url=PNG))

    # Another note gets its own copy.
    assert again["src"] != src
    assert NoteImage.objects.count() == 2


MP4 = "https://teletype.example/files/Vienna%20talk.mp4"
MP3 = "https://teletype.example/files/interview.mp3"
PDF = "https://teletype.example/files/notes%20[draft].pdf"


def mp4():
    # An ISO media header is enough to be told apart.
    return b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 64


def mp3():
    return b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 64


def pdf():
    return b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.mark.parametrize(
    ("url", "content", "kind", "markdown"),
    [
        (MP4, mp4, "video", "![Vienna talk.mp4]({src})"),
        (MP3, mp3, "audio", "![interview.mp3]({src})"),
        (PDF, pdf, "file", "![notes \\[draft\\].pdf]({src})"),
    ],
)
def test_import_any_file(call, user, web, url, content, kind, markdown):
    web[url] = content()

    result = structured(call("import_file", url=url))

    attachment = NoteImage.objects.get()
    assert attachment.kind == kind
    assert attachment.unused_since is not None
    assert result["kind"] == kind
    assert result["src"] == attachment.src
    assert result["markdown"] == markdown.format(src=attachment.src)
    assert result["size"] == len(web[url])
    assert "width" not in result
    assert attachment.original.read() == web[url]


def test_a_note_that_links_an_imported_file_keeps_it(call, user, web):
    web[PDF] = pdf()
    markdown = structured(call("import_file", url=PDF))["markdown"]

    item = structured(call("capture", text=f"Vienna\n\n{markdown}"))

    attachment = NoteImage.objects.get()
    assert str(attachment.note_id) == item["id"]
    assert attachment.unused_since is None


def test_an_image_over_its_limit_is_not_imported(call, monkeypatch, web):
    monkeypatch.setattr("apps.mcp.tools.MAX_PASTED_SIZE", 10)
    web[PNG] = png()

    assert "The image is over" in failure(call("import_file", url=PNG))
    assert not NoteImage.objects.exists()


def test_a_file_over_the_upload_limit_is_not_imported(call, settings, web):
    settings.UPLOAD_MAX_SIZE = 10
    web[PDF] = pdf()

    assert "The file is over" in failure(call("import_file", url=PDF))
    assert not NoteImage.objects.exists()


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (b"<!DOCTYPE html><html><body>A post</body></html>", "is a web page"),
        (BlockedURL("Refusing to connect"), "Couldn't download"),
        (TransientFetchError("timeout"), "try again"),
    ],
)
def test_what_isn_t_imported(call, web, answer, error):
    web[PNG] = answer

    assert error in failure(call("import_file", url=PNG))
    assert not NoteImage.objects.exists()


def test_only_web_addresses_are_imported(call, web):
    assert "url" in failure(call("import_file", url="ftp://example.com/a.png"))


CHAT_FILE = {
    "download_url": "https://files.example/download/abc?sig=1",
    "file_id": "file_abc",
    "mime_type": "image/png",
    "file_name": "cover.png",
}


def test_import_a_file_from_the_conversation(call, user, web):
    web[CHAT_FILE["download_url"]] = png()

    result = structured(call("import_file", file=CHAT_FILE))

    image = NoteImage.objects.get()
    assert result["src"] == f"attachments/{image.id}.png"
    assert result["filename"] == "cover.png"
    # Its address is temporary: it is known by its id instead.
    assert result["source_url"] is None
    assert image.metadata["chat_file_id"] == "file_abc"


def test_the_same_file_twice_is_one_image(call, user, web):
    web[CHAT_FILE["download_url"]] = png()

    first = structured(call("import_file", file=CHAT_FILE))
    again = structured(call("import_file", file=CHAT_FILE))

    assert first["src"] == again["src"]
    assert web["asked"] == [CHAT_FILE["download_url"]]


def test_import_takes_a_url_or_a_file(call, web):
    assert "Send url" in failure(call("import_file"))
    assert "Send url" in failure(call("import_file", url=PNG, file=CHAT_FILE))


def test_import_says_which_argument_takes_a_chat_file(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})

    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    tool = tools["import_file"]
    assert tool["_meta"] == {"openai/fileParams": ["file"]}
    assert tool["inputSchema"]["properties"]["file"]["required"] == [
        "download_url",
        "file_id",
    ]
    # The rest have no client extensions.
    assert "_meta" not in tools["capture"]


def test_an_imported_image_becomes_a_cover_outside_the_text(call, user, web):
    web[PNG] = png()
    item = publish(note(user, "Trip plan"))
    src = structured(call("import_file", url=PNG))["src"]

    page = structured(call("update_page", id=str(item.id), image=src))

    assert page["image"] == src
    image = NoteImage.objects.get()
    assert image.note == item
    assert image.unused_since is None
    # Editing the text, without it, keeps it.
    call("edit_note", id=str(item.id), append="More.")
    image.refresh_from_db()
    assert image.unused_since is None


def test_a_cover_replaced_is_let_go(call, user, web):
    web[PNG] = png()
    item = publish(note(user, "Trip plan"))
    src = structured(call("import_file", url=PNG))["src"]
    call("update_page", id=str(item.id), image=src)

    call("update_page", id=str(item.id), image="none")

    image = NoteImage.objects.get()
    assert image.unused_since is not None


def test_a_cover_in_the_text_stays_when_replaced(call, user, web):
    web[PNG] = png()
    src = structured(call("import_file", url=PNG))["src"]
    item = Item.objects.get(
        id=structured(call("capture", text=f"Trip\n\n![]({src})"))["id"]
    )
    publish(item)
    call("update_page", id=str(item.id), image=src)

    call("update_page", id=str(item.id), image="")

    assert NoteImage.objects.get().unused_since is None


def test_a_cover_can_t_be_another_note_s_image(call, user, web):
    web[PNG] = png()
    src = structured(call("import_file", url=PNG))["src"]
    call("capture", text=f"![]({src})")
    item = publish(note(user, "Trip plan"))

    text = failure(call("update_page", id=str(item.id), image=src))

    assert text.startswith("image:")
    item.refresh_from_db()
    assert item.public_image == ""


def test_a_cover_can_t_be_made_up(call, user):
    item = publish(note(user, "Trip plan"))

    made_up = "attachments/0f8fad5b-d9cb-469f-a165-70867728950e.png"
    assert "image:" in failure(call("update_page", id=str(item.id), image=made_up))
    assert "image:" in failure(
        call("update_page", id=str(item.id), image="https://x.example/a.png")
    )


def test_a_cover_can_t_be_someone_else_s_upload(call, other_user, user, web):
    web[PNG] = png()
    src = structured(call("import_file", url=PNG))["src"]
    NoteImage.objects.update(owner=other_user)
    item = publish(note(user, "Trip plan"))

    assert "image:" in failure(call("update_page", id=str(item.id), image=src))


# Permissions


@pytest.fixture
def limit(user, key):
    """Leaves the connection with only these permissions."""

    def limit(*permissions):
        ApiToken.objects.filter(key_hash=ApiToken.hash(key)).update(
            permissions=list(permissions)
        )

    return limit


def listed_tools(mcp):
    response = mcp({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    return {tool["name"] for tool in response.json()["result"]["tools"]}


def test_a_personal_token_sees_every_tool(mcp):
    assert listed_tools(mcp) == set(TOOLS)


def test_read_only_tools_are_exactly_the_read_permission():
    for tool in TOOLS.values():
        assert (tool.permission == Permission.READ) == tool.read_only, tool.name


def test_only_allowed_tools_are_listed(mcp, limit):
    limit("read", "capture")

    tools = listed_tools(mcp)

    assert {"search_items", "get_item", "capture", "import_file"} <= tools
    assert not tools & {"edit_note", "archive", "delete", "publish_note", "create_blog"}


def test_a_tool_not_allowed_fails_saying_why(call, limit, user):
    limit("read")

    result = call("capture", text="Nope")

    assert result["isError"] is True
    assert '"Capture" permission' in result["content"][0]["text"]
    assert not Item.objects.filter(owner=user).exists()


def test_deleting_needs_its_own_permission(call, limit, user):
    item = note(user, "Keep me")
    limit("read", "capture", "edit", "publish")

    result = call("delete", item_ids=[str(item.id)])

    assert result["isError"] is True
    assert '"Delete" permission' in result["content"][0]["text"]
    assert Item.objects.filter(id=item.id).exists()


def test_publishing_needs_its_own_permission(call, limit, user):
    note = Item.objects.create(owner=user, kind=Item.Kind.NOTE, body="Private")
    limit("read", "capture", "edit")

    result = call("publish_note", id=str(note.id))

    assert result["isError"] is True
    assert '"Publish" permission' in result["content"][0]["text"]
    note.refresh_from_db()
    assert note.published_at is None


# Logos


@pytest.fixture
def connected(key):
    """Makes the connection one that went back to `host`."""

    def connected(host):
        ApiToken.objects.filter(key_hash=ApiToken.hash(key)).update(redirect_host=host)

    return connected


def handshake(mcp, **client_info):
    response = mcp(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "clientInfo": {"version": "1", **client_info},
            },
        }
    )
    assert response.status_code == 200


def test_what_an_assistant_makes_keeps_its_logo(call, connected, user):
    connected("claude.ai")

    structured(call("capture", text="A thought"))

    item = Item.objects.get(owner=user)
    assert (item.created_by, item.created_logo) == ("Claude", "claude")
    assert item.revisions.get().logo == "claude"


def test_a_personal_token_has_no_logo(call, user):
    structured(call("capture", text="A thought"))

    assert Item.objects.get(owner=user).created_logo == ""


def test_an_edit_keeps_the_logo_of_who_made_it(call, connected, user):
    connected("claude.ai")
    note = Item.objects.get(id=structured(call("capture", text="Old"))["id"])
    connected("chatgpt.com")

    structured(call("edit_note", id=str(note.id), body="New"))

    note.refresh_from_db()
    assert note.created_logo == "claude"
    assert note.edited_logo == "chatgpt"


def test_the_handshake_is_remembered(mcp, key):
    handshake(mcp, name="grok-bot", title="Grok Bot")

    assert ApiToken.objects.get(key_hash=ApiToken.hash(key)).client_app == (
        "grok-bot Grok Bot"
    )


@pytest.mark.parametrize("info", [None, "text", {"name": 3}, {}])
def test_a_strange_handshake_changes_nothing(mcp, key, info):
    response = mcp(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "clientInfo": info},
        }
    )

    assert response.status_code == 200
    assert ApiToken.objects.get(key_hash=ApiToken.hash(key)).client_app == ""


def test_grok_bot_is_told_apart_from_cursor(mcp, call, connected, user):
    connected("www.cursor.com")
    handshake(mcp, name="Grok Bot")

    structured(call("capture", text="A thought"))

    item = Item.objects.get(owner=user)
    assert (item.created_by, item.created_logo) == ("Grok Bot", "grokbot")


def test_cursor_stays_cursor(mcp, call, connected, user):
    connected("www.cursor.com")
    handshake(mcp, name="cursor-agent")

    structured(call("capture", text="A thought"))

    assert Item.objects.get(owner=user).created_logo == "cursor"


def test_hermes_agent_on_this_computer_keeps_its_logo(call, connected, key, user):
    client = OAuthClient.objects.create(name="Hermes Agent")
    ApiToken.objects.filter(key_hash=ApiToken.hash(key)).update(client=client)
    connected("127.0.0.1:27890")

    structured(call("capture", text="A thought"))

    item = Item.objects.get(owner=user)
    assert (item.created_by, item.created_logo) == ("Hermes Agent", "hermes")


def test_only_cursors_address_can_claim_grok_bot(mcp, call, connected, user):
    connected("evil.example")
    handshake(mcp, name="Grok Bot")

    structured(call("capture", text="A thought"))

    item = Item.objects.get(owner=user)
    assert (item.created_by, item.created_logo) == ("Claude", "")
