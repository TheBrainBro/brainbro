import pytest
from django.test import Client

from apps.accounts.models import ApiToken, Permission
from apps.items.models import Collection, Item, MemoryOperation


@pytest.mark.django_db
def test_scoped_token_contract_and_idempotency(user):
    from uuid import uuid4

    first = Collection.objects.create(owner=user, name="Hermes")
    other = Collection.objects.create(owner=user, name="Other")
    key = ApiToken.new_key()
    token = ApiToken(
        owner=user, name="Hermes", memory_collection_id=first.id,
        permissions=[Permission.READ, Permission.CAPTURE, Permission.EDIT],
    )
    token.set_key(key)
    token.save()
    client = Client(HTTP_AUTHORIZATION=f"Bearer {key}")

    def call(name, **arguments):
        response = client.post(
            "/api/mcp", data={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }, content_type="application/json"
        )
        assert response.status_code == 200
        return response.json()

    scoped = {"collection_id": str(first.id)}
    assert call("memory_status", **scoped)["result"]["structuredContent"]["writable"]
    assert "error" in call("search_items", query="secret")
    assert call("memory_search", collection_id=str(other.id), query="secret")["result"]["isError"]
    assert client.get("/api/items/").status_code in (401, 403)
    operation = {
        **scoped, "operation_id": str(uuid4()), "action": "add",
        "target": "memory", "text": "Synthetic test fact",
    }
    result = call("memory_apply", **operation)["result"]["structuredContent"]
    assert call("memory_apply", **operation)["result"]["structuredContent"] == result
    assert MemoryOperation.objects.count() == 1
    assert Item.objects.filter(owner=user, collections=first).count() == 1
    assert call("memory_apply", **{**operation, "text": "different"})["result"]["isError"]
    outside = Item.objects.create(owner=user, kind=Item.Kind.NOTE, status=Item.Status.ORGANIZED, title="Synthetic test fact", body="other")
    outside.collections.add(other)
    items = call("memory_search", **scoped, query="Synthetic test fact")["result"]["structuredContent"]["items"]
    assert [item["id"] for item in items] == [result["id"]]
    removal = {**operation, "operation_id": str(uuid4()), "action": "remove"}
    assert call("memory_apply", **removal)["result"]["structuredContent"]["archived"]
    assert call("memory_search", **scoped, query="Synthetic test fact")["result"]["structuredContent"]["items"] == []
    token.permissions = [Permission.READ]
    token.save(update_fields=["permissions"])
    assert "error" in call("memory_apply", **{**operation, "operation_id": str(uuid4())})
    first.delete()
    assert call("memory_status", **scoped)["result"]["isError"]
    assert client.get("/api/items/").status_code in (401, 403)


@pytest.mark.django_db
def test_personal_token_cannot_use_scoped_contract(user):
    _, key = ApiToken.issue(user, "Personal")
    client = Client(HTTP_AUTHORIZATION=f"Bearer {key}")
    response = client.post(
        "/api/mcp",
        data={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
              "params": {"name": "memory_status", "arguments": {}}},
        content_type="application/json",
    )
    assert "error" in response.json()
