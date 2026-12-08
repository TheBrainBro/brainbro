"""MCP surface for collection-bound memory credentials only."""

import hashlib
import json
import logging

from django.db import transaction
from rest_framework import serializers

from apps.accounts.models import Permission
from apps.items.models import Collection, Item, MemoryOperation

from . import server, tools

logger = logging.getLogger(__name__)
PROVENANCE = "\n\nSaved from a conversation in Hermes Agent."


class Scope(serializers.Serializer):
    collection_id = serializers.UUIDField()


class Search(Scope):
    query = serializers.CharField(max_length=500)
    limit = serializers.IntegerField(min_value=1, max_value=10, default=5)


class Apply(Scope):
    operation_id = serializers.UUIDField()
    action = serializers.ChoiceField(choices=["add", "replace", "remove"])
    target = serializers.ChoiceField(choices=["memory", "user"])
    text = serializers.CharField(max_length=4000)
    previous = serializers.CharField(max_length=4000, required=False)

    def validate(self, data):
        if (data["action"] == "replace") != ("previous" in data):
            raise serializers.ValidationError(
                "Previous content is required only for replace."
            )
        return data


def writable(token):
    return {Permission.READ, Permission.CAPTURE, Permission.EDIT} <= set(
        token.permissions
    )


def collection_for(token, data, *, lock=False):
    if token.memory_collection_id != data["collection_id"]:
        raise tools.ToolError("Collection does not match credential.")
    queryset = Collection.objects.filter(
        owner=token.owner, id=token.memory_collection_id, is_sample=False
    )
    if lock:
        queryset = queryset.select_for_update()
    collection = queryset.first()
    if collection is None:
        raise tools.ToolError("Memory collection is unavailable.")
    return collection


def status(token, data):
    collection = collection_for(token, data)
    return {
        "contract": 1,
        "collection_id": str(collection.id),
        "writable": writable(token),
    }


def notes(token, collection):
    return tools.owned_items(token.owner).filter(
        collections=collection,
        kind=Item.Kind.NOTE,
        album__isnull=True,
        status=Item.Status.ORGANIZED,
    )


def search(token, data):
    collection = collection_for(token, data)
    matches = tools.find(notes(token, collection), data["query"]).order_by(
        "-rank", "-created_at"
    )
    return {
        "items": [
            {"id": str(item.id), "title": item.title, "body": item.body[:4200]}
            for item in matches[: data["limit"]]
        ]
    }


def title(target, text):
    digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]
    snippet = " ".join(text.split())[:75]
    return f"Hermes memory ({target}, {digest}): {snippet}"


def exact_note(token, collection, target, text):
    candidates = list(
        notes(token, collection)
        .filter(title=title(target, text))
        .select_for_update()
        .order_by("id")[:2]
    )
    if len(candidates) > 1:
        raise tools.ToolError("Duplicate memories require manual reconciliation.")
    if not candidates:
        return None
    item = candidates[0]
    if item.body != text.strip() + PROVENANCE:
        raise tools.ToolError("Memory was manually edited; reconcile before mutation.")
    if item.published_at or set(item.collections.values_list("id", flat=True)) != {
        collection.id
    }:
        raise tools.ToolError("Memory is published or shared; refusing mutation.")
    return item


@transaction.atomic
def apply(token, data):
    if not writable(token):
        raise tools.ToolError("Credential does not allow memory writes.")
    collection = collection_for(token, data, lock=True)
    # Serialize mutations across token rotations and concurrent clients.
    operation_id = data["operation_id"]
    digest = hashlib.sha256(
        json.dumps(data, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()
    receipt = MemoryOperation.objects.filter(
        owner=token.owner, collection=collection, operation_id=operation_id
    ).first()
    if receipt:
        if receipt.digest != digest:
            raise tools.ToolError(
                "Operation ID was already used with different content."
            )
        return receipt.result

    action, target, text = data["action"], data["target"], data["text"]
    current = exact_note(token, collection, target, text)
    if action == "remove":
        if current:
            tools.archive(token.owner, {"item_ids": [current.id]})
        result = {"applied": True, "archived": current is not None}
    else:
        previous = data.get("previous")
        old = exact_note(token, collection, target, previous) if previous else None
        if old and current and old.id != current.id:
            tools.archive(token.owner, {"item_ids": [old.id]})
        if current:
            item_id = current.id
        elif old:
            updated = tools.edit_note(
                token.owner,
                {
                    "id": old.id,
                    "version": old.version,
                    "title": title(target, text),
                    "body": text.strip() + PROVENANCE,
                },
            )
            item_id = updated["id"]
        else:
            created = tools.capture(
                token.owner,
                {
                    "kind": Item.Kind.NOTE,
                    "title": title(target, text),
                    "text": text.strip() + PROVENANCE,
                    "collection_id": collection.id,
                },
            )
            item_id = created["id"]
        result = {"applied": True, "id": str(item_id)}

    MemoryOperation.objects.create(
        owner=token.owner,
        collection=collection,
        operation_id=operation_id,
        digest=digest,
        result=result,
    )
    return result


CONTRACT = {
    "memory_status": (
        Scope,
        status,
        True,
        {"collection_id": {"type": "string"}},
        ["collection_id"],
    ),
    "memory_search": (
        Search,
        search,
        True,
        {
            "collection_id": {"type": "string"},
            "query": {"type": "string"},
            "limit": {"type": "integer"},
        },
        ["collection_id", "query"],
    ),
    "memory_apply": (
        Apply,
        apply,
        False,
        {
            "collection_id": {"type": "string"},
            "operation_id": {"type": "string"},
            "action": {"enum": ["add", "replace", "remove"]},
            "target": {"enum": ["memory", "user"]},
            "text": {"type": "string"},
            "previous": {"type": "string"},
        },
        ["collection_id", "operation_id", "action", "target", "text"],
    ),
}


def list_tools(token):
    return {
        "tools": [
            {
                "name": name,
                "description": "Collection-scoped memory operation.",
                "inputSchema": {
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                "annotations": {"readOnlyHint": read_only, "idempotentHint": True},
            }
            for name, (_, _, read_only, properties, required) in CONTRACT.items()
            if read_only or writable(token)
        ]
    }


def call_tool(token, request_id, params):
    name = params.get("name")
    spec = CONTRACT.get(name) if isinstance(name, str) else None
    if spec is None or (not spec[2] and not writable(token)):
        return server.error(request_id, server.INVALID_PARAMS, "Tool is not permitted.")
    serializer, fn, _, properties, _ = spec
    arguments = params.get("arguments")
    if not isinstance(arguments, dict) or set(arguments) - set(properties):
        return server.error(request_id, server.INVALID_PARAMS, "Invalid arguments.")
    payload = serializer(data=arguments)
    if not payload.is_valid():
        return server.error(
            request_id, server.INVALID_PARAMS, "Invalid memory arguments."
        )
    try:
        value = fn(token, payload.validated_data)
    except tools.ToolError:
        result = {
            "isError": True,
            "content": [{"type": "text", "text": "Memory operation refused."}],
        }
    except Exception:
        # Never log user memory, request arguments or exception payloads.
        logger.warning("Scoped memory operation failed.")
        return server.error(
            request_id, server.INTERNAL_ERROR, "Memory operation failed."
        )
    else:
        result = {
            "structuredContent": value,
            "content": [{"type": "text", "text": json.dumps(value)}],
            "isError": False,
        }
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def handle(token, message):
    request_id, method = message["id"], message["method"]
    params = message.get("params") or {}
    if not isinstance(params, dict):
        return server.error(request_id, server.INVALID_PARAMS, "Invalid parameters.")
    if Permission.READ not in token.permissions:
        return server.error(
            request_id, server.INVALID_REQUEST, "Memory read permission required."
        )
    if method in {"initialize", "ping"}:
        reply = server.handle(token.owner, message, token.permissions)
        if method == "initialize" and "result" in reply:
            reply["result"]["instructions"] = "Collection-bound Hermes memory only."
        return reply
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": list_tools(token)}
    if method == "tools/call":
        return call_tool(token, request_id, params)
    return server.error(request_id, server.METHOD_NOT_FOUND, "Method not permitted.")
