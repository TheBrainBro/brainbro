from io import StringIO
from uuid import UUID, uuid4

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client

from apps.accounts.models import ApiToken, Permission
from apps.items.models import Collection, Item, MemoryOperation


def issue(user, collection, *, write=False):
    output = StringIO()
    call_command(
        "issue_memory_token",
        user.username,
        str(collection.id),
        write=write,
        stdout=output,
    )
    key = output.getvalue().strip()
    token = ApiToken.objects.get(key_hash=ApiToken.hash(key))
    return token, Client(HTTP_AUTHORIZATION=f"Bearer {key}")


def call(client, name, **arguments):
    response = client.post(
        "/api/mcp",
        data={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        },
        content_type="application/json",
    )
    assert response.status_code == 200
    return response.json()


def add_payload(collection):
    return {
        "collection_id": str(collection.id),
        "operation_id": str(uuid4()),
        "action": "add",
        "target": "memory",
        "text": "Synthetic test fact",
    }


def test_scoped_token_contract_and_idempotency(user):
    first = Collection.objects.create(owner=user, name="Hermes")
    other = Collection.objects.create(owner=user, name="Other")
    token, client = issue(user, first, write=True)
    scoped = {"collection_id": str(first.id)}
    assert call(client, "memory_status", **scoped)["result"]["structuredContent"][
        "writable"
    ]
    assert "error" in call(client, "search_items", query="secret")
    assert call(client, "memory_search", collection_id=str(other.id), query="secret")[
        "result"
    ]["isError"]
    assert client.get("/api/items/").status_code in (401, 403)
    operation = add_payload(first)
    result = call(client, "memory_apply", **operation)["result"]["structuredContent"]
    assert call(client, "memory_apply", **operation)["result"]["structuredContent"] == (
        result
    )
    receipt = MemoryOperation.objects.get(
        owner=user, collection=first, operation_id=operation["operation_id"]
    )
    assert isinstance(receipt.pk, UUID)
    assert receipt.created_at is not None and receipt.updated_at is not None
    assert receipt.result == result
    assert MemoryOperation.objects.count() == 1
    assert Item.objects.filter(owner=user, collections=first).count() == 1
    assert call(client, "memory_apply", **{**operation, "text": "different"})["result"][
        "isError"
    ]
    outside = Item.objects.create(
        owner=user,
        kind=Item.Kind.NOTE,
        status=Item.Status.ORGANIZED,
        title="Synthetic test fact",
        body="other",
    )
    outside.collections.add(other)
    items = call(client, "memory_search", **scoped, query="Synthetic test fact")[
        "result"
    ]["structuredContent"]["items"]
    assert [item["id"] for item in items] == [result["id"]]

    replacement = {
        **operation,
        "operation_id": str(uuid4()),
        "action": "replace",
        "previous": operation["text"],
        "text": "Updated test fact",
    }
    assert (
        call(client, "memory_apply", **replacement)["result"]["structuredContent"]["id"]
        == result["id"]
    )
    assert "Updated test fact" in Item.objects.get(id=result["id"]).body
    removal = {
        **operation,
        "operation_id": str(uuid4()),
        "action": "remove",
        "text": replacement["text"],
    }
    assert call(client, "memory_apply", **removal)["result"]["structuredContent"][
        "archived"
    ]
    assert (
        call(client, "memory_search", **scoped, query="Updated test fact")["result"][
            "structuredContent"
        ]["items"]
        == []
    )
    token.permissions = [Permission.READ]
    token.save(update_fields=["permissions"])
    assert "error" in call(
        client, "memory_apply", **{**operation, "operation_id": str(uuid4())}
    )
    first.delete()
    assert not MemoryOperation.objects.filter(owner=user).exists()
    assert call(client, "memory_status", **scoped)["result"]["isError"]
    assert client.get("/api/items/").status_code in (401, 403)


def test_read_only_and_foreign_collection(user, other_user):
    first = Collection.objects.create(owner=user, name="Hermes")
    other = Collection.objects.create(owner=other_user, name="Other")
    with pytest.raises(CommandError):
        issue(user, other)
    token, client = issue(user, first)
    assert token.permissions == [Permission.READ]
    assert not call(client, "memory_status", collection_id=str(first.id))["result"][
        "structuredContent"
    ]["writable"]
    assert "error" in call(client, "memory_apply", **add_payload(first))
    token.delete()
    response = client.post(
        "/api/mcp",
        data={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        content_type="application/json",
    )
    assert response.status_code in (401, 403)


def test_personal_token_cannot_use_scoped_contract(user):
    _, key = ApiToken.issue(user, "Personal")
    client = Client(HTTP_AUTHORIZATION=f"Bearer {key}")
    assert "error" in call(client, "memory_status")


def test_manually_modified_note_is_not_overwritten(user):
    collection = Collection.objects.create(owner=user, name="Hermes")
    _, client = issue(user, collection, write=True)
    payload = add_payload(collection)
    result = call(client, "memory_apply", **payload)["result"]["structuredContent"]
    item = Item.objects.get(id=result["id"])
    item.body = "User edited the note"
    item.save(update_fields=["body"])
    payload["operation_id"] = str(uuid4())
    assert call(client, "memory_apply", **payload)["result"]["isError"]
    item.refresh_from_db()
    assert item.body == "User edited the note"
    assert Item.objects.filter(owner=user, collections=collection).count() == 1
