"""
What an assistant can do in BrainBro through MCP. Everything acts as the token's
owner, through the same code the app uses. Reading, capturing, editing notes,
organizing, archiving, publishing notes, setting up blogs and deleting, which
moves items to the trash, where the user can restore them.
"""

import posixpath
import re
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Count, F, OuterRef, Q, Subquery
from django.utils import timezone
from rest_framework import serializers

from apps.accounts.models import Permission
from apps.accounts.quota import QuotaExceeded, check_room
from apps.boards.editing import MAX_CHANGES, Canvas, UnknownItem, item_ids_added
from apps.boards.layout import LayoutError, item_ids, migrate_layout, prune_layout
from apps.boards.models import Board
from apps.boards.placing import PlacingError, add_items
from apps.boards.views import save_layout
from apps.collab.documents import body_written
from apps.core import public_address
from apps.history.models import Revision
from apps.items.capture import normalize_url
from apps.items.models import (
    Collection,
    CollectionItem,
    Item,
    ItemPassage,
    NoteImage,
)
from apps.items.note_images import MAX_PASTED_SIZE, UNUSED_GRACE
from apps.items.notes import save_attachment, sync_images
from apps.items.previews import HTML_TYPES
from apps.items.safe_http import FetchError, TransientFetchError, fetch
from apps.items.search import find
from apps.items.serializers import TriageSerializer
from apps.items.titles import note_title
from apps.items.uploads import UploadTooLarge, inspect_upload
from apps.items.views import PageSerializer, capture_text, page_settings, triage
from apps.mcp.models import CaptureKey, capture_keys_since
from apps.public.models import Redirect, Site
from apps.public.publishing import (
    SLUG_RULE,
    NotPublished,
    SlugTaken,
    UnknownImage,
    is_valid_slug,
    publish,
    save_page,
    unpublish,
)
from apps.public.redirects import InvalidRedirect, delete_redirects, save_redirects
from apps.public.sites import (
    filed_notes,
    public_url,
    public_urls,
    site_categories,
    site_url,
)
from apps.public.tasks import verify_site
from apps.public.views import SiteSerializer

# How much of a body lists show; `get_item` has all of it.
EXCERPT_LENGTH = 300
MAX_LIMIT = 100
MAX_IDS = 500
# Whole items are long: fewer of them per call than summaries.
MAX_FULL_ITEMS = 50
# About an hour of speech. Longer recordings come back cut at this length.
MAX_TRANSCRIPT_CHARS = 60_000
MAX_REPLACEMENTS = 50
MAX_REDIRECTS = 200

Action = TriageSerializer.Action

# The request the tools run in: for whole addresses, and the app's own checks.
current_request = ContextVar("mcp_request")


@contextmanager
def serving(request):
    token = current_request.set(request)
    try:
        yield
    finally:
        current_request.reset(token)


def absolute(url):
    """
    `/@ana/trip` on this server as `https://<public address>/@ana/trip`; a
    blog's as is.
    """
    return public_address.absolute(current_request.get(), url)


class ToolError(ValueError):
    """A failure the assistant can do something about; shown to it as is."""


@dataclass
class Tool:
    name: str
    title: str
    description: str
    # The arguments, checked by `arguments` and described to the client by
    # `schema` (JSON Schema).
    arguments: type[serializers.Serializer]
    schema: dict
    run_with: Callable
    permission: Permission
    read_only: bool = False
    idempotent: bool = False
    destructive: bool = False
    # Out of reach for a connection limited to some collections: what it
    # does is about the whole account (the inbox, boards, publishing).
    whole_account: bool = False
    required: list = field(default_factory=list)
    # Client extensions to the definition (its `_meta`), like OpenAI's.
    meta: dict = field(default_factory=dict)

    def definition(self):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {
                "type": "object",
                "properties": self.schema,
                "required": self.required,
                "additionalProperties": False,
            },
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                # Only the user's own BrainBro, nothing outside it.
                "openWorldHint": False,
            },
            **({"_meta": self.meta} if self.meta else {}),
        }

    def run(self, user, arguments):
        payload = self.arguments(data=arguments)
        if not payload.is_valid():
            raise ToolError(describe(payload.errors))
        return self.run_with(user, payload.validated_data)


def describe(errors):
    """DRF's errors as one line: `ids: This field is required.`."""
    parts = []
    for name, messages in errors.items():
        if isinstance(messages, dict):
            messages = [describe(messages)]
        text = " ".join(str(message) for message in messages)
        parts.append(text if name == "non_field_errors" else f"{name}: {text}")
    return " ".join(parts)


def item_title(item):
    if item.title:
        return item.title
    if item.kind == Item.Kind.NOTE:
        # Named after its body, as the app shows it.
        return note_title(item.body, fallback="")
    return item.metadata.get("title", "")


def item_summary(item):
    summary = {
        "id": item.id,
        "kind": item.kind,
        "status": item.status,
        "title": item_title(item),
        "collections": [
            {"id": collection.id, "name": collection.name}
            for collection in item.collections.all()
        ],
        "created_at": item.created_at,
        "updated_at": item.updated_at,
        # Who made it and through what: "user", or the app's name.
        "created_by": item.created_by or "user",
        "created_via": item.created_via or "unknown",
    }
    if item.edited_at:
        summary["edited_by"] = item.edited_by or "user"
        summary["edited_at"] = item.edited_at
    if item.url:
        summary["url"] = item.url
    if item.kind == Item.Kind.NOTE:
        # Null while private; published, where anyone reads it.
        summary["published_at"] = item.published_at
        if item.published_at:
            summary["public_url"] = absolute(public_url(item))
            summary["listed"] = item.public_listed
    if item.body:
        excerpt = item.body[:EXCERPT_LENGTH]
        summary["excerpt"] = excerpt + ("…" if len(item.body) > EXCERPT_LENGTH else "")
    return summary


def timestamp(seconds):
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02}:{seconds:02}"
    return f"{minutes}:{seconds:02}"


def transcripts(items):
    """
    What is said in each recording, a line per passage that starts at its
    time in the recording, by item id. Only what was transcribed from the
    file the item has now; recordings with nothing transcribed are left out.
    """
    recordings = [item.pk for item in items if item.kind == Item.Kind.AUDIO]
    if not recordings:
        return {}
    passages = (
        ItemPassage.objects.filter(
            item_id__in=recordings, item__file_index__source=F("item__file")
        )
        .order_by("item_id", "position")
        .values_list("item_id", "text", "start_seconds")
    )
    lines = {}
    for item_id, text, start in passages:
        line = " ".join(text.split())
        if start is not None:
            line = f"[{timestamp(start)}] {line}"
        lines.setdefault(item_id, []).append(line)
    found = {}
    for item_id, item_lines in lines.items():
        text = "\n".join(item_lines)
        found[item_id] = {"transcript": text[:MAX_TRANSCRIPT_CHARS]}
        if len(text) > MAX_TRANSCRIPT_CHARS:
            found[item_id]["transcript_truncated"] = True
    return found


def item_details(item, transcript=None):
    details = item_summary(item)
    details.pop("excerpt", None)
    details["body"] = item.body
    if item.kind == Item.Kind.NOTE:
        # Sent back to `edit_note`, so it can't overwrite edits made since.
        details["version"] = item.version
    meta = item.metadata
    for key in ("description", "site_name", "author", "filename", "mime", "size"):
        if meta.get(key):
            details[key] = meta[key]
    if item.kind == Item.Kind.ALBUM:
        images = sorted(item.album_items.all(), key=lambda image: image.album_position)
        details["images"] = [item_summary(image) for image in images]
    if transcript:
        details.update(transcript)
    return details


# Reach: a connection limited to some collections (`ApiToken.collection_ids`)
# only finds what is in them and in the collections nested in them. Anything
# else is "not found" for it, and the tools about the whole account (the
# inbox, boards, publishing) are hidden. Everything goes through the
# `owned_*` helpers below, so each tool gets it for free.


def limited_token():
    """The token of the request being served, if it is limited."""
    request = current_request.get(None)
    token = getattr(request, "auth", None)
    return token if token is not None and token.limited else None


def reach_roots(user):
    """
    The collections a limited connection was given, in the order chosen;
    deleted ones are gone, and never widen what it reaches.
    """
    ids = [id for id in map(parse_id, limited_token().collection_ids) if id]
    found = Collection.objects.filter(owner=user, id__in=ids, is_sample=False)
    by_id = found.in_bulk()
    return [by_id[id] for id in ids if id in by_id]


def reach(user):
    """
    The ids of the collections this connection reaches, with the ones in
    them; None when it reaches the whole account.
    """
    token = limited_token()
    if token is None:
        return None
    request = current_request.get()
    # Once per request: a tool asks several times.
    if getattr(request, "mcp_reach", None) is None:
        roots = reach_roots(user)
        request.mcp_reach = collections_and_below(user, [c.id for c in roots])
    return request.mcp_reach


def parse_id(value):
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def reach_hint(user):
    """What a limited connection is told with every "not found"."""
    if limited_token() is None:
        return ""
    roots = reach_roots(user)
    if not roots:
        return (
            " This connection is limited to collections that were deleted, so "
            "it reaches nothing: the user can choose others in BrainBro, in "
            "Settings \u2192 AI assistants."
        )
    names = ", ".join(f"{c.name!r} (id {c.id})" for c in roots)
    return (
        f" This connection can only reach {names}, and the collections in "
        "them: nothing else in the account is there for it."
    )


def in_reach(user, items):
    """`items`, without those out of this connection's reach."""
    ids = reach(user)
    if ids is None:
        return items
    within = CollectionItem.objects.filter(collection_id__in=ids).values("item_id")
    # An album's images are reached through their album.
    return items.filter(Q(pk__in=within) | Q(album__in=within))


def owned_items(user):
    items = Item.objects.filter(owner=user, is_sample=False)
    return in_reach(user, items).prefetch_related("collections")


def owned_collections_queryset(user):
    collections = Collection.objects.filter(owner=user, is_sample=False)
    ids = reach(user)
    return collections if ids is None else collections.filter(id__in=ids)


# What to do about an id that isn't there, said with every "not found".
FIND_ITEMS = "search_items or list_inbox give the ids of existing items."
FIND_COLLECTIONS = "list_collections gives every collection's id."
FIND_BOARDS = "list_boards gives every board's id."


def no_item(user, ids):
    return ToolError(
        f"No item with id {', '.join(map(str, ids))}. {FIND_ITEMS}{reach_hint(user)}"
    )


def no_collection(user, ids):
    return ToolError(
        f"No collection with id {', '.join(map(str, ids))}. "
        f"{FIND_COLLECTIONS}{reach_hint(user)}"
    )


def owned_collection(user, collection_id):
    collection = owned_collections_queryset(user).filter(id=collection_id).first()
    if collection is None:
        raise no_collection(user, [collection_id])
    return collection


def owned_collections(user, ids):
    found = list(owned_collections_queryset(user).filter(id__in=ids))
    if len(found) != len(set(ids)):
        raise no_collection(user, set(ids) - {c.id for c in found})
    return found


def owned_items_by_id(user, ids):
    """The user's items with these ids; an album's images don't count."""
    items = in_reach(user, Item.objects.filter(owner=user, id__in=ids)).filter(
        album__isnull=True
    )
    found = set(items.values_list("id", flat=True))
    if missing := set(ids) - found:
        raise no_item(user, missing)
    return items


# Search


class SearchArguments(serializers.Serializer):
    query = serializers.CharField(max_length=500)
    collection_id = serializers.UUIDField(required=False)
    limit = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT, default=20)


def collection_and_below(user, collection):
    """The ids of `collection` and every collection nested in it."""
    return collections_and_below(user, [collection.id])


def collections_and_below(user, roots):
    """The ids of the `roots` and every collection nested in them."""
    children = {}
    for id, parent in Collection.objects.filter(owner=user).values_list(
        "id", "parent_id"
    ):
        children.setdefault(parent, []).append(id)
    ids, pending = set(), list(roots)
    while pending:
        id = pending.pop()
        if id not in ids:
            ids.add(id)
            pending.extend(children.get(id, []))
    return ids


def search_items(user, data):
    # Albums' images show up through their album (`get_item`).
    items = owned_items(user).filter(album__isnull=True)
    if "collection_id" in data:
        collection = owned_collection(user, data["collection_id"])
        within = CollectionItem.objects.filter(
            collection_id__in=collection_and_below(user, collection)
        )
        items = items.filter(pk__in=within.values("item_id"))
    matches = find(items, data["query"]).order_by("-rank", "-created_at")
    return {
        "items": [
            # Rounded: two decimals are all a threshold needs.
            {**item_summary(item), "score": round(item.score, 2)}
            for item in matches[: data["limit"]]
        ]
    }


# Get items


class ItemArguments(serializers.Serializer):
    id = serializers.UUIDField()


def get_item(user, data):
    item = (
        owned_items(user)
        .prefetch_related("album_items__collections")
        .filter(id=data["id"])
        .first()
    )
    if item is None:
        raise no_item(user, [data["id"]])
    return item_details(item, transcripts([item]).get(item.pk))


class ItemsArguments(serializers.Serializer):
    ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=MAX_FULL_ITEMS
    )


def get_items(user, data):
    # In the order asked for; ids that aren't the user's are just missing.
    ids = list(dict.fromkeys(data["ids"]))
    found = owned_items(user).prefetch_related("album_items__collections").in_bulk(ids)
    said = transcripts(found.values())
    return {
        "items": [
            item_details(found[item_id], said.get(item_id))
            for item_id in ids
            if item_id in found
        ],
        "missing": [item_id for item_id in ids if item_id not in found],
    }


# The inbox


class PageArguments(serializers.Serializer):
    limit = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT, default=50)
    offset = serializers.IntegerField(min_value=0, default=0)


def list_inbox(user, data):
    # In the order the app shows: last sorted in (or captured) first.
    items = (
        owned_items(user)
        .filter(status=Item.Status.INBOX, album__isnull=True)
        .order_by("-inbox_rank", "-created_at")
    )
    start, end = data["offset"], data["offset"] + data["limit"]
    return {
        "total": items.count(),
        "items": [item_summary(item) for item in items[start:end]],
    }


# Collections


class NoArguments(serializers.Serializer):
    pass


def collection_summary(collection, item_count):
    return {
        "id": collection.id,
        "name": collection.name,
        "kind": collection.kind,
        "parent": collection.parent_id,
        "item_count": item_count,
    }


def list_collections(user, data):
    # In the order they were sorted by hand, as the app shows.
    collections = (
        owned_collections_queryset(user)
        .annotate(
            item_count=Count("items", filter=Q(items__status=Item.Status.ORGANIZED))
        )
        .order_by("-rank", "name")
    )
    return {
        "collections": [
            collection_summary(collection, collection.item_count)
            for collection in collections
        ]
    }


class CollectionItemsArguments(PageArguments):
    collection_id = serializers.UUIDField()


def list_collection_items(user, data):
    collection = owned_collection(user, data["collection_id"])
    # What is in it now, in the order it was sorted by hand, as the app shows.
    place = CollectionItem.objects.filter(
        item=OuterRef("pk"), collection=collection
    ).values("rank")[:1]
    items = (
        owned_items(user)
        .filter(collections=collection, status=Item.Status.ORGANIZED)
        .annotate(place=Subquery(place))
        .order_by("-place", "-created_at")
    )
    start, end = data["offset"], data["offset"] + data["limit"]
    return {
        "collection": {"id": collection.id, "name": collection.name},
        "total": items.count(),
        "items": [item_summary(item) for item in items[start:end]],
    }


class CreateCollectionArguments(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    kind = serializers.ChoiceField(
        choices=Collection.Kind.choices, default=Collection.Kind.RESOURCE
    )
    parent_id = serializers.UUIDField(required=False, allow_null=True)


def create_collection(user, data):
    parent = None
    if data.get("parent_id"):
        parent = owned_collection(user, data["parent_id"])
    elif limited_token():
        # At the top, it would be out of this connection's reach at once.
        raise ToolError(f"Give a parent_id.{reach_hint(user)}")
    # Names are unique side by side, whatever the case.
    clash = Collection.objects.filter(
        owner=user, parent=parent, name__iexact=data["name"]
    ).first()
    if clash:
        raise ToolError(
            f"A collection named {clash.name!r} exists there (id {clash.id}): "
            "use it, or pick another name."
        )
    collection = Collection.objects.create(
        owner=user, name=data["name"], kind=data["kind"], parent=parent
    )
    return collection_summary(collection, 0)


# Capture


class CaptureArguments(serializers.Serializer):
    text = serializers.CharField(max_length=100_000, trim_whitespace=False)
    kind = serializers.ChoiceField(
        choices=[Item.Kind.NOTE, Item.Kind.LINK], required=False
    )
    title = serializers.CharField(max_length=500, required=False, allow_blank=True)
    collection_id = serializers.UUIDField(required=False)
    idempotency_key = serializers.CharField(max_length=255, required=False)

    def validate_text(self, value):
        if not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value


def capture(user, data):
    kind = data.get("kind")
    if kind == Item.Kind.LINK and not normalize_url(data["text"]):
        raise ToolError("text: A link must be one http(s) URL and nothing else.")
    key = data.get("idempotency_key")
    with transaction.atomic():
        if key:
            reserved, earlier = reserve_capture_key(key)
            if earlier:
                # A retry: the item as it is now, archived or edited since too.
                item = owned_items(user).filter(id=earlier.item_id).first()
                if item is None:
                    raise ToolError(
                        "A capture with this idempotency_key already saved an "
                        "item, which this connection can't reach anymore. "
                        f"Nothing was saved.{reach_hint(user)}"
                    )
                return {**item_details(item), "replayed": True}
        collection = None
        if "collection_id" in data:
            collection = owned_collection(user, data["collection_id"])
        elif limited_token():
            collection = capture_collection(user)
        # Without a kind, one URL alone is a link and anything else a note, as
        # when pasting in the app.
        note = Item.Kind.NOTE if kind == Item.Kind.NOTE else None
        item = capture_text(user, data["text"], note, collection)
        if data.get("title"):
            item.title = data["title"]
            item.save(update_fields=["title"])
        if key:
            reserved.item = item
            reserved.save(update_fields=["item", "updated_at"])
    return item_details(owned_items(user).get(id=item.id))


def capture_collection(user):
    """
    Where a limited connection's capture goes without a `collection_id`: an
    inbox it can't see would lose it, so its only collection.
    """
    roots = reach_roots(user)
    if len(roots) != 1:
        raise ToolError(f"Give a collection_id.{reach_hint(user)}")
    return roots[0]


def reserve_capture_key(key):
    """
    `(reserved, None)` when this connection hasn't used `key` lately: the key
    is now taken, for the item about to be made. `(None, earlier)` when it
    has. A capture with the same key running at the same time waits for this
    one to finish, then finds it as `earlier`.
    """
    token = current_request.get().auth
    keys = CaptureKey.objects.filter(token=token, key=key)
    # Forgotten, even if the daily cleanup hasn't run yet.
    keys.filter(created_at__lt=capture_keys_since()).delete()
    try:
        with transaction.atomic():
            return CaptureKey.objects.create(token=token, key=key), None
    except IntegrityError:
        return None, keys.get()


# Edit a note


def markdown(**options):
    # Markdown is kept exactly as written.
    return serializers.CharField(max_length=100_000, trim_whitespace=False, **options)


class ReplacementArguments(serializers.Serializer):
    old_text = markdown()
    new_text = markdown(allow_blank=True)


# The ways to change a body short of rewriting it.
PARTIAL_EDITS = ("replace", "prepend", "append")


class EditNoteArguments(serializers.Serializer):
    id = serializers.UUIDField()
    title = serializers.CharField(max_length=500, required=False, allow_blank=True)
    body = markdown(required=False, allow_blank=True)
    replace = serializers.ListField(
        child=ReplacementArguments(),
        required=False,
        allow_empty=False,
        max_length=MAX_REPLACEMENTS,
    )
    prepend = markdown(required=False)
    append = markdown(required=False)
    version = serializers.CharField(max_length=64, required=False)

    def validate(self, data):
        partial = [name for name in PARTIAL_EDITS if name in data]
        if "title" not in data and "body" not in data and not partial:
            raise serializers.ValidationError(
                "Send a title, a body, or replace, prepend or append."
            )
        if "body" in data and partial:
            raise serializers.ValidationError(
                f"body replaces the whole note: send it alone, or use "
                f"{', '.join(partial)} without it."
            )
        return data


def edit_body(body, data):
    """
    `body` with the partial edits in `data` applied: the replacements in
    order, each on the result of the one before, then prepend and append.
    Raises without changing anything if one replacement doesn't match once.
    """
    for index, change in enumerate(data.get("replace", [])):
        matches = body.count(change["old_text"])
        if matches != 1:
            hint = (
                "Read the note again with get_item and copy the text exactly."
                if matches == 0
                else "Include more of the text around it so it matches once."
            )
            raise ToolError(
                f"replace[{index}]: old_text appears {matches} times in the note, "
                f"it must appear exactly once. {hint} Nothing was saved."
            )
        body = body.replace(change["old_text"], change["new_text"])
    # On a line of their own, not glued to the text next to them.
    if prepend := data.get("prepend"):
        joint = "" if not body or prepend.endswith("\n") else "\n"
        body = prepend + joint + body
    if append := data.get("append"):
        joint = "" if not body or body.endswith("\n") else "\n"
        body = body + joint + append
    return body


@transaction.atomic
def edit_note(user, data):
    item = owned_items(user).select_for_update().filter(id=data["id"]).first()
    if item is None:
        raise no_item(user, [data["id"]])
    if item.kind != Item.Kind.NOTE:
        raise ToolError(
            f"Only notes can be edited, and this item is a {item.kind}. "
            "capture makes a new note."
        )
    if "version" in data and data["version"] != item.version:
        raise ToolError(
            "The note changed since you read it: get it again with get_item "
            "and redo the edit on what it says now. Nothing was saved."
        )
    if any(name in data for name in PARTIAL_EDITS):
        data["body"] = edit_body(item.body, data)
    fields = [name for name in ("title", "body") if name in data]
    if any(data[name] != getattr(item, name) for name in fields):
        item.mark_edited()
        fields += Item.EDIT_FIELDS
    for name in ("title", "body"):
        if name in data:
            setattr(item, name, data[name])
    item.save(update_fields=[*fields, "updated_at"])
    if "body" in data:
        sync_images(item)
        # Open in the app: the edit merges into it live, under its name.
        body_written(item)
    return item_details(owned_items(user).get(id=item.id))


# History


class RevisionsArguments(PageArguments):
    id = serializers.UUIDField()
    limit = serializers.IntegerField(min_value=1, max_value=MAX_LIMIT, default=20)


def revision_summary(revision):
    summary = {
        "id": revision.id,
        # Named after its text if untitled, as `get_item` names the note.
        "title": revision.title or note_title(revision.body, fallback=""),
        # Who saved it and through what: "user", or the app's name.
        "by": revision.by or "user",
        "via": revision.via or "unknown",
        "started_at": revision.created_at,
        "saved_at": revision.updated_at,
    }
    if revision.restored_from_id:
        summary["restored_from"] = revision.restored_from_id
    return summary


def list_revisions(user, data):
    note = owned_items(user).filter(id=data["id"]).first()
    if note is None:
        raise no_item(user, [data["id"]])
    if note.kind != Item.Kind.NOTE:
        raise ToolError(f"Only notes have revisions, and this item is a {note.kind}.")
    revisions = Revision.objects.filter(item=note).order_by("-created_at")
    start, end = data["offset"], data["offset"] + data["limit"]
    return {
        "total": revisions.count(),
        "revisions": [revision_summary(revision) for revision in revisions[start:end]],
    }


class RevisionArguments(serializers.Serializer):
    revision_id = serializers.UUIDField()


def get_revision(user, data):
    revision = Revision.objects.filter(
        owner=user, id=data["revision_id"], item__in=owned_items(user).values("pk")
    ).first()
    if revision is None:
        raise ToolError(
            f"No revision with id {data['revision_id']}. list_revisions gives "
            "the ids of a note's revisions."
        )
    return {
        **revision_summary(revision),
        "note_id": revision.item_id,
        "body": revision.body,
    }


# Organize and archive


class OrganizeArguments(serializers.Serializer):
    item_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=MAX_IDS
    )
    collection_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=MAX_IDS
    )


def summaries(user, ids):
    return {
        "items": [item_summary(item) for item in owned_items(user).filter(id__in=ids)]
    }


def organize(user, data):
    items = owned_items_by_id(user, data["item_ids"])
    collections = owned_collections(user, data["collection_ids"])
    triage(items, Action.ORGANIZE, collections)
    return summaries(user, data["item_ids"])


class ArchiveArguments(serializers.Serializer):
    item_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=MAX_IDS
    )


def archive(user, data):
    items = owned_items_by_id(user, data["item_ids"])
    triage(items, Action.ARCHIVE)
    # Not the items: out of their collections, a limited connection no
    # longer reaches them.
    return {"archived": data["item_ids"]}


class DeleteArguments(ArchiveArguments):
    pass


def delete(user, data):
    """Moves the items to the trash, as deleting them in the app does."""
    items = owned_items_by_id(user, data["item_ids"])
    triage(items, Action.DELETE)
    return {"deleted": data["item_ids"]}


# Boards


def owned_board(user, board_id):
    board = Board.objects.filter(owner=user, id=board_id, is_sample=False).first()
    if board is None:
        raise ToolError(f"No board with id {board_id}. {FIND_BOARDS}")
    return board


def list_boards(user, data):
    # In the order the app lists them.
    boards = (
        Board.objects.filter(owner=user, is_sample=False)
        .annotate(item_count=Count("items"))
        .order_by("-rank", "-updated_at")
    )
    return {
        "boards": [
            {
                "id": board.id,
                "title": board.title,
                "item_count": board.item_count,
                "updated_at": board.updated_at,
            }
            for board in boards
        ]
    }


class BoardArguments(serializers.Serializer):
    board_id = serializers.UUIDField()


def board_summary(board):
    return {"id": board.id, "title": board.title, "revision": board.revision}


def get_board(user, data):
    """
    A board in space: its nodes (items, sticky notes, pen lines) in reading
    order (top to bottom, then left to right), its groups and its edges, with
    absolute positions and sizes.
    """
    board = owned_board(user, data["board_id"])
    items = {str(item.id): item for item in owned_items(user).filter(boards=board)}
    layout = prune_layout(migrate_layout(board.layout), set(items))
    canvas = Canvas(layout, {item_id: item.kind for item_id, item in items.items()})

    def place(entry, size):
        width, height = size
        return {
            "x": round(entry["x"], 1),
            "y": round(entry["y"], 1),
            "w": round(width, 1),
            "h": round(height, 1),
            "group": entry["parent"],
        }

    nodes = []
    for node in sorted(canvas.nodes.values(), key=lambda n: (n["y"], n["x"])):
        seen = {"id": node["id"], "type": node["type"]}
        if node["type"] == "item":
            seen["item"] = item_summary(items[node["item"]])
        elif node["type"] == "sticky":
            seen.update(text=node["text"], color=node["color"])
        else:
            seen.update(color=node["color"], width=node["width"])
        nodes.append({**seen, **place(node, canvas.size(node))})
    return {
        "board": board_summary(board),
        "groups": [
            {
                "id": group["id"],
                "title": group["title"],
                "color": group["color"],
                **place(group, (group["w"], group["h"])),
            }
            for group in canvas.groups.values()
        ],
        "nodes": nodes,
        "edges": [
            {
                key: edge[key]
                for key in (
                    "id",
                    "source",
                    "target",
                    "label",
                    "arrow",
                    "stroke",
                    "color",
                )
            }
            for edge in canvas.edges.values()
        ],
    }


class CreateBoardArguments(serializers.Serializer):
    title = serializers.CharField(max_length=200)


def create_board(user, data):
    board = Board.objects.create(owner=user, title=data["title"])
    return board_summary(board)


class RenameBoardArguments(BoardArguments):
    title = serializers.CharField(max_length=200)


def rename_board(user, data):
    board = owned_board(user, data["board_id"])
    if board.title != data["title"]:
        board.title = data["title"]
        board.save(update_fields=["title", "updated_at"])
    return board_summary(board)


class EditBoardArguments(BoardArguments):
    revision = serializers.IntegerField(min_value=1, required=False)
    # Checked change by change in `Canvas.apply`, which says where.
    changes = serializers.ListField(
        child=serializers.DictField(), allow_empty=False, max_length=MAX_CHANGES
    )


@transaction.atomic
def edit_board(user, data):
    board = owned_board(user, data["board_id"])
    board = Board.objects.select_for_update().get(id=board.id)
    if "revision" in data and data["revision"] != board.revision:
        raise ToolError(
            "The board changed since you read it: get it again with get_board "
            "and redo the changes on what it holds now. Nothing was saved."
        )
    layout = migrate_layout(board.layout)
    wanted = item_ids(layout) | item_ids_added(data["changes"])
    kinds = {
        str(item_id): kind
        for item_id, kind in owned_items(user)
        .filter(id__in=wanted)
        .values_list("id", "kind")
    }
    canvas = Canvas(prune_layout(layout, set(kinds)), kinds)
    try:
        ids = canvas.apply(data["changes"])
        layout = canvas.layout()
    except UnknownItem as error:
        raise ToolError(f"{error} {FIND_ITEMS} Nothing was saved.") from None
    except LayoutError as error:
        raise ToolError(
            f"{error} Nothing was saved. get_board shows what is on the board now."
        ) from None
    save_layout(board, layout)
    return {"board": board_summary(board), "ids": ids}


class AddToBoardArguments(BoardArguments):
    item_ids = serializers.ListField(
        child=serializers.UUIDField(), allow_empty=False, max_length=MAX_IDS
    )


def add_to_board(user, data):
    board = owned_board(user, data["board_id"])
    ids = list(dict.fromkeys(data["item_ids"]))
    found = owned_items_by_id(user, ids).in_bulk()
    try:
        added = add_items(board, [found[item_id] for item_id in ids])
    except PlacingError as error:
        raise ToolError(str(error)) from None
    return {
        "board": board_summary(Board.objects.get(id=board.id)),
        "added": added,
        "already_there": [item_id for item_id in ids if item_id not in added],
    }


# Publishing


def owned_note(user, note_id):
    note = owned_items(user).filter(id=note_id).first()
    if note is None:
        raise no_item(user, [note_id])
    if note.kind != Item.Kind.NOTE:
        raise ToolError(f"Only notes can be published, and this item is a {note.kind}.")
    return note


def publication(note):
    return {
        "id": note.id,
        "title": item_title(note),
        "slug": note.public_slug,
        "published_at": note.published_at,
        "public_url": absolute(public_url(note)) if note.published_at else None,
        "listed": note.public_listed,
    }


SLUG_TAKEN = (
    "slug: Another of the user's notes already has this address: pick another. "
    "Nothing was saved."
)


def published_date(**options):
    return serializers.DateTimeField(
        required=False, validators=[not_in_the_future], **options
    )


def not_in_the_future(value):
    if value > timezone.now():
        raise serializers.ValidationError(
            "It can't be in the future: a published note is public at once."
        )


class PublishArguments(serializers.Serializer):
    id = serializers.UUIDField()
    slug = serializers.CharField(max_length=80, required=False)
    published_at = published_date()
    listed = serializers.BooleanField(required=False)

    def validate_slug(self, value):
        if not is_valid_slug(value):
            raise serializers.ValidationError(SLUG_RULE)
        return value


def publish_note(user, data):
    note = owned_note(user, data["id"])
    try:
        publish(note, data.get("slug"), data.get("published_at"), data.get("listed"))
    except SlugTaken:
        raise ToolError(SLUG_TAKEN) from None
    return publication(note)


def unpublish_note(user, data):
    return publication(unpublish(owned_note(user, data["id"])))


def page(note):
    settings = page_settings(note)
    # Its image is in the app, behind the user's sign-in: no use to an assistant.
    settings["preview"].pop("image_url")
    return {
        **publication(note),
        **settings,
        "address": absolute(settings["address"]),
    }


def note_with_page(user, note_id):
    note = owned_note(user, note_id)
    if not note.public_slug:
        raise ToolError(
            "This note was never published, so it has no page yet: publish_note "
            "first, when the user asks for it."
        )
    return note


def get_page(user, data):
    return page(note_with_page(user, data["id"]))


class UpdatePageArguments(PageSerializer):
    id = serializers.UUIDField()
    published_at = published_date()
    listed = serializers.BooleanField(required=False)

    def validate(self, data):
        if not set(data) - {"id"}:
            raise serializers.ValidationError(
                "Send a slug, a title, a description, an image, published_at or listed."
            )
        return data


def update_page(user, data):
    note = note_with_page(user, data.pop("id"))
    try:
        save_page(note, data)
    except SlugTaken:
        raise ToolError(SLUG_TAKEN) from None
    except NotPublished:
        raise ToolError(
            "published_at: This note is private now, and its date is when it "
            "went public: publish_note takes published_at, when the user asks "
            "to publish it. Nothing was saved."
        ) from None
    except UnknownImage:
        raise ToolError(
            "image: Not one of this note's images, nor a file from import_file "
            "that no other note uses. Bring a new one in with import_file and "
            "pass its src. Nothing was saved."
        ) from None
    return page(note)


# Blogs

FIND_BLOGS = "list_blogs gives every blog's id."
# The app's names for what the tools call otherwise.
BLOG_FIELDS = {"domain": "hostname", "collection_id": "collection"}


def blog_details(site):
    details = SiteSerializer(site, context={"request": current_request.get()}).data
    collection = site.collection
    return {
        "id": details["id"],
        "domain": details["hostname"],
        "url": details["url"],
        "status": details["status"],
        "collection": (
            {"id": collection.id, "name": collection.name} if collection else None
        ),
        "title": details["title"],
        "name": site.name,
        "description": details["description"],
        "author": details["author"],
        "author_url": details["author_url"],
        "show_author": details["show_author"],
        "links": details["links"],
        "powered_by": details["powered_by"],
        "categories": [
            {
                "name": category.name,
                "collection_id": category.collection_id,
                "url": site_url(site, f"/c/{category.slug}"),
            }
            for category in site_categories(site)
        ],
        "records": details["records"],
        "pending_domain": details["pending_hostname"] or None,
        "pending_status": (
            details["pending_status"] if details["pending_hostname"] else None
        ),
        "checked_at": details["checked_at"],
        "verified_at": details["verified_at"],
        "created_at": details["created_at"],
    }


def owned_sites(user):
    return Site.objects.filter(owner=user).select_related("collection")


def owned_site(user, site_id):
    site = owned_sites(user).filter(id=site_id).first()
    if site is None:
        raise ToolError(f"No blog with id {site_id}. {FIND_BLOGS}")
    return site


def list_blogs(user, data):
    return {"blogs": [blog_details(site) for site in owned_sites(user)]}


class LinkArguments(serializers.Serializer):
    name = serializers.CharField()
    url = serializers.CharField()


class BlogArguments(serializers.Serializer):
    domain = serializers.CharField(max_length=253)
    collection_id = serializers.UUIDField(required=False, allow_null=True)
    title = serializers.CharField(required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True)
    author = serializers.CharField(required=False, allow_blank=True)
    author_url = serializers.CharField(required=False, allow_blank=True)
    show_author = serializers.BooleanField(required=False)
    links = serializers.ListField(child=LinkArguments(), required=False)
    powered_by = serializers.BooleanField(required=False)


def save_blog(user, data, site=None):
    """Through the app's own checks: the domain, the collection, the links."""
    if data.get("collection_id"):
        owned_collection(user, data["collection_id"])
    fields = {BLOG_FIELDS.get(name, name): value for name, value in data.items()}
    payload = SiteSerializer(
        site,
        data=fields,
        partial=site is not None,
        context={"request": current_request.get()},
    )
    if not payload.is_valid():
        names = {field: name for name, field in BLOG_FIELDS.items()}
        errors = {
            names.get(name, name): value for name, value in payload.errors.items()
        }
        raise ToolError(f"{describe(errors)} Nothing was saved.")
    return blog_details(payload.save(owner=user))


def create_blog(user, data):
    return save_blog(user, data)


class UpdateBlogArguments(BlogArguments):
    id = serializers.UUIDField()
    domain = serializers.CharField(max_length=253, required=False)

    def validate(self, data):
        if not set(data) - {"id"}:
            raise serializers.ValidationError("Send at least one setting to change.")
        return data


def update_blog(user, data):
    site = owned_site(user, data.pop("id"))
    return save_blog(user, data, site)


class BlogIdArguments(serializers.Serializer):
    id = serializers.UUIDField()


def verify_blog(user, data):
    # As the app does: the lookup runs in the worker, and the blog says how it went.
    site = owned_site(user, data["id"])
    site.start_check()
    verify_site.delay(str(site.id))
    return blog_details(owned_site(user, site.id))


class BlogPostsArguments(PageArguments):
    id = serializers.UUIDField()


def blog_posts(site):
    """Its notes, published first (newest first), then its drafts."""
    return (
        filed_notes(site)
        .filter(is_sample=False)
        .order_by(F("published_at").desc(nulls_last=True), "-created_at")
    )


def list_blog_posts(user, data):
    site = owned_site(user, data["id"])
    posts = blog_posts(site)
    start, end = data["offset"], data["offset"] + data["limit"]
    page_of = list(posts[start:end])
    public = [post for post in page_of if post.published_at]
    readable = {
        note_id: absolute(url) for note_id, url in public_urls(public).items() if url
    }
    return {
        "blog": {"id": site.id, "domain": site.hostname, "status": site.status},
        "total": posts.count(),
        "posts": [
            {
                "id": post.id,
                "title": item_title(post),
                "slug": post.public_slug or None,
                "status": "published" if post.published_at else "draft",
                "listed": post.public_listed,
                "published_at": post.published_at,
                # On the blog's domain, once it is verified and serving.
                "url": (
                    site_url(site, f"/{post.public_slug}")
                    if post.published_at
                    else None
                ),
                # Where anyone reads it now.
                "public_url": readable.get(post.id),
                "created_at": post.created_at,
                "updated_at": post.updated_at,
            }
            for post in page_of
        ],
    }


# Redirects


class RedirectPairArguments(serializers.Serializer):
    from_path = serializers.CharField(max_length=2048)
    to = serializers.CharField(max_length=2048)


class SetRedirectsArguments(serializers.Serializer):
    id = serializers.UUIDField()
    redirects = serializers.ListField(
        child=RedirectPairArguments(), allow_empty=False, max_length=MAX_REDIRECTS
    )


def redirect_summary(redirect):
    return {
        "from_path": redirect.path,
        "to": redirect.target,
        "updated_at": redirect.updated_at,
    }


def set_redirects(user, data):
    site = owned_site(user, data["id"])
    pairs = [(pair["from_path"], pair["to"]) for pair in data["redirects"]]
    try:
        saved = save_redirects(site, pairs)
    except InvalidRedirect as invalid:
        raise ToolError(f"{invalid} Nothing was saved.") from None
    return {
        "blog": {"id": site.id, "domain": site.hostname, "status": site.status},
        "redirects": [redirect_summary(redirect) for redirect in saved],
    }


class DeleteRedirectsArguments(serializers.Serializer):
    id = serializers.UUIDField()
    paths = serializers.ListField(
        child=serializers.CharField(max_length=2048),
        allow_empty=False,
        max_length=MAX_REDIRECTS,
    )


def remove_redirects(user, data):
    site = owned_site(user, data["id"])
    deleted, missing = delete_redirects(site, data["paths"])
    return {
        "blog": {"id": site.id, "domain": site.hostname, "status": site.status},
        "deleted": deleted,
        "not_found": missing,
    }


class ListRedirectsArguments(PageArguments):
    id = serializers.UUIDField()


def list_redirects(user, data):
    site = owned_site(user, data["id"])
    redirects = Redirect.objects.filter(site=site)
    start, end = data["offset"], data["offset"] + data["limit"]
    return {
        "blog": {"id": site.id, "domain": site.hostname, "status": site.status},
        "total": redirects.count(),
        "redirects": [redirect_summary(r) for r in redirects[start:end]],
    }


# Files


def http_url(value):
    if urlsplit(value).scheme not in ("http", "https"):
        raise serializers.ValidationError("Use an http(s) URL.")


class ChatFileArguments(serializers.Serializer):
    """
    A file from the conversation, as OpenAI's clients hand one to a tool
    (`openai/fileParams`): a temporary address to download it from.
    """

    download_url = serializers.URLField(max_length=4096, validators=[http_url])
    file_id = serializers.CharField(max_length=200)
    mime_type = serializers.CharField(max_length=200, required=False, allow_blank=True)
    file_name = serializers.CharField(max_length=255, required=False, allow_blank=True)


class ImportFileArguments(serializers.Serializer):
    url = serializers.URLField(max_length=2048, required=False, validators=[http_url])
    file = ChatFileArguments(required=False)

    def validate(self, data):
        if ("url" in data) == ("file" in data):
            raise serializers.ValidationError(
                "Send url, a file's address, or file, one from the conversation."
            )
        return data


def alt_text(name):
    """`name` as the text of a Markdown image, its brackets escaped."""
    return re.sub(r"([\\\[\]])", r"\\\1", name)


def imported_file(attachment):
    metadata = attachment.metadata
    # As the editor writes a pasted file: an image, whatever it is. Images
    # need no text; other files' cards show their name.
    alt = (
        ""
        if attachment.kind == NoteImage.Kind.IMAGE
        else alt_text(metadata["filename"])
    )
    summary = {
        "id": attachment.id,
        "src": attachment.src,
        "kind": attachment.kind,
        "markdown": f"![{alt}]({attachment.src})",
        "filename": metadata.get("filename"),
        "mime": metadata.get("mime"),
        "size": metadata.get("size"),
        "source_url": metadata.get("source_url"),
    }
    if attachment.kind == NoteImage.Kind.IMAGE:
        summary["width"] = metadata.get("width")
        summary["height"] = metadata.get("height")
    return summary


def import_file(user, data):
    chat_file = data.get("file")
    if chat_file:
        # Its address works for a while only: the file is known by its id.
        url = chat_file["download_url"]
        origin = {"chat_file_id": chat_file["file_id"]}
        source = "The file"
    else:
        url = data["url"]
        origin = {"source_url": url}
        source = url
    # Asked twice (a retry): the copy no note uses yet, or one let go.
    known = (
        NoteImage.objects.filter(
            Q(note__isnull=True) | Q(unused_since__isnull=False),
            owner=user,
            source=NoteImage.Source.PASTED,
            **{f"metadata__{key}": value for key, value in origin.items()},
        )
        .order_by("-created_at")
        .first()
    )
    if known:
        return imported_file(known)
    limit = settings.UPLOAD_MAX_SIZE // (1024 * 1024)
    try:
        fetched = fetch(url, max_bytes=settings.UPLOAD_MAX_SIZE)
    except TransientFetchError:
        raise ToolError(
            f"{source} didn't answer, or is busy: try again in a while. "
            "Nothing was saved."
        ) from None
    except FetchError as failed:
        what = "the file" if chat_file else url
        raise ToolError(
            f"Couldn't download {what}: {failed}. Nothing was saved."
        ) from None
    name = (chat_file or {}).get("file_name") or (
        unquote(posixpath.basename(urlsplit(fetched.url).path)) or "file"
    )
    file = ContentFile(fetched.content, name=name)
    try:
        upload = inspect_upload(file)
    except UploadTooLarge:
        raise ToolError(f"The file is over {limit} MB. Nothing was saved.") from None
    if upload.mime in HTML_TYPES:
        raise ToolError(
            f"{source} is a web page, not a file: save it as a link with capture. "
            "Nothing was saved."
        )
    if upload.kind == Item.Kind.IMAGE and file.size > MAX_PASTED_SIZE:
        raise ToolError(
            f"The image is over {MAX_PASTED_SIZE // (1024 * 1024)} MB. "
            "Nothing was saved."
        )
    try:
        check_room(user, file.size)
    except QuotaExceeded as exc:
        raise ToolError(f"{exc} Nothing was saved.") from None
    # As one pasted into a note: unused until a note links it.
    attachment = save_attachment(user, file, upload, **origin)
    return imported_file(attachment)


UUID = {"type": "string", "format": "uuid"}
# A file from the conversation, in the shape OpenAI's clients send (see
# ChatFileArguments).
CHAT_FILE = {
    "type": "object",
    "description": "A file from this conversation, instead of url.",
    "properties": {
        "download_url": {"type": "string", "format": "uri"},
        "file_id": {"type": "string"},
        "mime_type": {"type": "string"},
        "file_name": {"type": "string"},
    },
    "required": ["download_url", "file_id"],
    "additionalProperties": False,
}
IDS = {"type": "array", "items": UUID, "minItems": 1, "maxItems": MAX_IDS}
LIMIT = {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT}
OFFSET = {"type": "integer", "minimum": 0}
MARKDOWN = {"type": "string", "description": "Markdown."}
LISTED = {
    "type": "boolean",
    "description": (
        "false makes it unlisted: anyone with its address can read it, but it "
        "shows on no list, feed or sitemap and search engines don't index it. "
        "true lists it. Without it, it stays as it was."
    ),
}
PUBLISHED_AT = {
    "type": "string",
    "format": "date-time",
    "description": (
        "The date its page shows and its blog sorts by, ISO 8601 (like "
        "2021-05-03T10:00:00Z), not in the future. For a post moved from "
        "elsewhere, the date it was first published there."
    ),
}
LINKS = {
    "type": "array",
    "maxItems": 10,
    "items": {
        "type": "object",
        "properties": {
            "name": {"type": "string", "maxLength": 60},
            "url": {"type": "string", "format": "uri"},
        },
        "required": ["name", "url"],
        "additionalProperties": False,
    },
    "description": "Shown on its index, under the description. Replaces them all.",
}

NULLABLE_SIZE = {"type": ["number", "null"], "minimum": 1, "maximum": 10_000}
# One change to a board: which fields each op takes is in its description.
BOARD_CHANGE = {
    "type": "object",
    "properties": {
        "op": {
            "type": "string",
            "enum": [
                "add_item",
                "add_sticky",
                "add_group",
                "add_stroke",
                "add_edge",
                "update",
                "remove",
            ],
        },
        "id": {"type": "string", "maxLength": 64},
        "item_id": UUID,
        "x": {"type": "number"},
        "y": {"type": "number"},
        "w": NULLABLE_SIZE,
        "h": NULLABLE_SIZE,
        "group": {"type": ["string", "null"]},
        "text": {"type": "string", "maxLength": 5000},
        "title": {"type": "string", "maxLength": 500},
        "color": {"type": "string", "description": "Hex, or empty for the default."},
        "points": {
            "type": "array",
            "items": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2,
            },
        },
        "width": {"type": "number", "minimum": 0.5, "maximum": 64},
        "source": {"type": "string"},
        "target": {"type": "string"},
        "label": {"type": "string", "maxLength": 500},
        "arrow": {"type": "string", "enum": ["end", "none", "both"]},
        "stroke": {"type": "string", "enum": ["solid", "dashed"]},
    },
    "required": ["op"],
    "additionalProperties": False,
}

TOOLS = {
    tool.name: tool
    for tool in [
        Tool(
            name="search_items",
            permission=Permission.READ,
            title="Search items",
            description=(
                "Search the user's notes, links, images, recordings and files, "
                "archived ones included, by words and by meaning: items about the same "
                "thing match without sharing a word, in any language. Items "
                "with every word come first; typos are tolerated. Best "
                "matches first, bodies cut short. Semantic search can return "
                "loose candidates: use only results relevant to the user's "
                "request, and never mention unrelated results.\n\n"
                "Use it before capture, to find a note to update instead of "
                "saving a duplicate, and whenever the user asks what they "
                "have on a topic. Then get_item or get_items for the whole "
                "text. To see what was captured lately, use list_inbox "
                "instead.\n\n"
                "Each result has a score from 0 to 1: 1 is every word of the "
                "query, or something that means the same; lower scores are "
                "partial or loose matches, and 0 only typos. With "
                "collection_id, it searches that collection and the ones "
                "nested in it.\n\n"
                'Example: {"query": "sourdough starter"}'
            ),
            arguments=SearchArguments,
            schema={
                "query": {
                    "type": "string",
                    "description": "Distinctive words, or a short phrase.",
                },
                "collection_id": {
                    **UUID,
                    "description": (
                        "Search only this collection and its sub-collections. "
                        + FIND_COLLECTIONS
                    ),
                },
                "limit": LIMIT,
            },
            required=["query"],
            run_with=search_items,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="get_item",
            permission=Permission.READ,
            title="Get an item",
            description=(
                "One item in full: a note's whole Markdown body and its "
                "version, a link's URL and preview, an album's images, what "
                "is said in a recording (transcript, with the time each line "
                f"starts, cut at {MAX_TRANSCRIPT_CHARS} characters). Read a "
                "note with it before edit_note, and pass the version along. "
                "For several items at once, use get_items."
            ),
            arguments=ItemArguments,
            schema={"id": UUID},
            required=["id"],
            run_with=get_item,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="get_items",
            permission=Permission.READ,
            title="Get several items",
            description=(
                f"Up to {MAX_FULL_ITEMS} items in full, in one call, in the "
                "order asked for: the same as get_item for each. Ids that "
                "don't exist come back in missing instead of failing the "
                "call. Use it after a search or a listing, to read the "
                "items that look relevant.\n\n"
                'Example: {"ids": ["<id>", "<id>"]}'
            ),
            arguments=ItemsArguments,
            schema={"ids": {**IDS, "maxItems": MAX_FULL_ITEMS}},
            required=["ids"],
            run_with=get_items,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="list_inbox",
            permission=Permission.READ,
            whole_account=True,
            title="List the inbox",
            description=(
                "What is waiting in the inbox to be sorted, newest first, as "
                "the app shows it, with the total. Bodies are cut short. Use "
                "it when the user asks what they captured lately or wants "
                "help sorting it; to find something specific, search_items "
                "is better. Page with limit and offset."
            ),
            arguments=PageArguments,
            schema={"limit": LIMIT, "offset": OFFSET},
            run_with=list_inbox,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="list_collections",
            permission=Permission.READ,
            title="List collections",
            description=(
                "Every collection: its id, name, kind (project, area or "
                "resource), parent collection (null at the top) and how many "
                "items are in it. Check it before create_collection, so you "
                "use a collection that already exists, and before capture or "
                "organize to get the ids."
            ),
            arguments=NoArguments,
            schema={},
            run_with=list_collections,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="list_collection_items",
            permission=Permission.READ,
            title="List a collection's items",
            description=(
                "The items organized in a collection, in the order the user "
                "sorted them, with the total. Bodies are cut short: use "
                "get_items for the whole text. Page with limit and offset."
            ),
            arguments=CollectionItemsArguments,
            schema={"collection_id": UUID, "limit": LIMIT, "offset": OFFSET},
            required=["collection_id"],
            run_with=list_collection_items,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="create_collection",
            permission=Permission.EDIT,
            title="Create a collection",
            description=(
                "Makes a new, empty collection. Kinds follow PARA: project "
                "(a goal with an end, like a trip), area (an ongoing "
                "responsibility, like health) or resource (a topic of "
                "interest, the default). With parent_id it goes inside "
                "another collection. Only when the user asks for it or "
                "agrees: check list_collections first, and reuse one that "
                "already covers it. Names are unique within a parent.\n\n"
                'Example: {"name": "Japan trip", "kind": "project"}'
            ),
            arguments=CreateCollectionArguments,
            schema={
                "name": {"type": "string", "maxLength": 120},
                "kind": {"type": "string", "enum": list(Collection.Kind.values)},
                "parent_id": {**UUID, "description": "The collection it goes in."},
            },
            required=["name"],
            run_with=create_collection,
        ),
        Tool(
            name="capture",
            permission=Permission.CAPTURE,
            title="Capture a note or link",
            description=(
                "Saves a new note (Markdown) or link into the inbox, or "
                "straight into a collection with collection_id when the user "
                "says where it goes. Without kind, text that is exactly one "
                "URL becomes a link and anything else a note.\n\n"
                "Search first: if a note on the same thing exists, update it "
                "with edit_note instead. Give notes a short title, and say in "
                "the body where the content came from (a URL, or this "
                "conversation).\n\n"
                "Saving on your own and retrying after a timeout? Send an "
                "idempotency_key: a capture with a key this connection used "
                "in the last 24 hours saves nothing and returns the item the "
                "first one made, as it is now, with replayed: true. The key "
                "names the write, whatever the text: use a new one for each "
                "new capture.\n\n"
                'Example: {"title": "Pasta dough", "text": "3 eggs, 300 g '
                'flour.\\n\\nFrom a chat with the user."}'
            ),
            arguments=CaptureArguments,
            schema={
                "text": {
                    "type": "string",
                    "description": "The note's Markdown, or the link's URL.",
                },
                "title": {"type": "string", "description": "A short title."},
                "kind": {"type": "string", "enum": ["note", "link"]},
                "collection_id": UUID,
                "idempotency_key": {
                    "type": "string",
                    "maxLength": 255,
                    "description": (
                        "Any unique string for this write, sent again "
                        "unchanged when retrying it."
                    ),
                },
            },
            required=["text"],
            run_with=capture,
        ),
        Tool(
            name="edit_note",
            permission=Permission.EDIT,
            title="Edit a note",
            description=(
                "Changes a note. Prefer the partial edits, which leave the "
                "rest of the note exactly as it is: replace swaps old_text "
                "for new_text (each old_text must appear exactly once, and "
                "if one doesn't nothing is saved), prepend and append add "
                "text on lines of their own at the start or the end. body "
                "replaces the whole note: only for real rewrites, and not "
                "together with the partial edits. title renames it.\n\n"
                "Pass the version from get_item: if the user edited the note "
                "since, nothing is saved and you should read it again. The "
                "result has the new version, for the next edit.\n\n"
                'Example: {"id": "<id>", "version": "<version>", "replace": '
                '[{"old_text": "- [ ] Book flights", "new_text": "- [x] Book '
                'flights"}], "append": "- [ ] Book the hotel"}'
            ),
            arguments=EditNoteArguments,
            schema={
                "id": UUID,
                "version": {"type": "string"},
                "title": {"type": "string"},
                "replace": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_REPLACEMENTS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "old_text": {"type": "string"},
                            "new_text": {"type": "string"},
                        },
                        "required": ["old_text", "new_text"],
                        "additionalProperties": False,
                    },
                    "description": "Applied in order, all or none.",
                },
                "prepend": MARKDOWN,
                "append": MARKDOWN,
                "body": {**MARKDOWN, "description": "The whole new body."},
            },
            required=["id"],
            run_with=edit_note,
        ),
        Tool(
            name="list_revisions",
            permission=Permission.READ,
            title="List a note's revisions",
            description=(
                "The history of a note, newest first: each revision says who "
                'saved it ("user", or an assistant\'s name), through what, '
                "and when. Saves by the same author a few minutes apart are "
                "one revision; restored_from marks the user bringing back an "
                "older one. The first is what the note holds now. Use it when "
                "the user asks what changed in a note, or who changed it; "
                "get_revision has a revision's whole text. Only the user "
                "restores revisions, in the app. Page with limit and offset."
            ),
            arguments=RevisionsArguments,
            schema={"id": UUID, "limit": LIMIT, "offset": OFFSET},
            required=["id"],
            run_with=list_revisions,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="get_revision",
            permission=Permission.READ,
            title="Get a revision",
            description=(
                "One revision of a note in full: its title and Markdown body "
                "as they were then. Compare it with get_item to see what "
                "changed since."
            ),
            arguments=RevisionArguments,
            schema={"revision_id": UUID},
            required=["revision_id"],
            run_with=get_revision,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="organize",
            permission=Permission.EDIT,
            title="Organize into collections",
            description=(
                "Adds items to one or more collections and takes them out of "
                "the inbox. Items keep the collections they were already in. "
                "Only when the user asks to sort or file things: what the "
                "assistant captures stays in the inbox otherwise, for the "
                "user to review."
            ),
            arguments=OrganizeArguments,
            schema={"item_ids": IDS, "collection_ids": IDS},
            required=["item_ids", "collection_ids"],
            run_with=organize,
            idempotent=True,
        ),
        Tool(
            name="archive",
            permission=Permission.EDIT,
            title="Archive items",
            description=(
                "Keeps items but takes them out of the way: out of the inbox "
                "and out of their collections. Nothing is deleted, and search "
                "still finds them. Only when the user asks for it."
            ),
            arguments=ArchiveArguments,
            schema={"item_ids": IDS},
            required=["item_ids"],
            run_with=archive,
            idempotent=True,
        ),
        Tool(
            name="delete",
            permission=Permission.DELETE,
            title="Delete items",
            description=(
                "Moves items to the trash: they leave the inbox, collections "
                "and boards, and search no longer finds them. The user can "
                "restore them from the trash for 30 days, then they are gone "
                "for good. Deleting an album takes its images with it. Only "
                "when the user asks to delete or forget something; to only "
                "take it out of the way, archive it."
            ),
            arguments=DeleteArguments,
            schema={"item_ids": IDS},
            required=["item_ids"],
            run_with=delete,
            destructive=True,
        ),
        Tool(
            name="list_boards",
            permission=Permission.READ,
            whole_account=True,
            title="List boards",
            description=(
                "Every board (a canvas where the user lays items out in "
                "space): its id, title and how many items are on it."
            ),
            arguments=NoArguments,
            schema={},
            run_with=list_boards,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="get_board",
            permission=Permission.READ,
            whole_account=True,
            title="Get a board",
            description=(
                "A board as it is laid out, to picture it before changing it. "
                "Positions are absolute, on the canvas, in pixels: x grows to "
                "the right and y downwards, and x and y are a box's top-left "
                "corner. nodes are its cards in reading order (top to bottom, "
                "left to right): items (with a summary; get_items has their "
                "whole text), sticky notes and pen lines. groups are frames "
                "that hold cards and other groups (group is the id of the one "
                "a card or group is in, or null). edges connect two nodes or "
                "groups. Item cards without a set height show their natural "
                "one, an estimate: they grow with their content. revision is "
                "for edit_board."
            ),
            arguments=BoardArguments,
            schema={"board_id": UUID},
            required=["board_id"],
            run_with=get_board,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="add_to_board",
            permission=Permission.EDIT,
            whole_account=True,
            title="Add items to a board",
            description=(
                "Puts existing items on a board, where the app puts new "
                "cards: near the middle of the last view, one under the "
                "other, without covering others. Items already there stay "
                "where they are. Items on a board leave the inbox. Only when "
                "the user asks for it.\n\n"
                'Example: {"board_id": "<id>", "item_ids": ["<id>"]}'
            ),
            arguments=AddToBoardArguments,
            schema={"board_id": UUID, "item_ids": IDS},
            required=["board_id", "item_ids"],
            run_with=add_to_board,
            idempotent=True,
        ),
        Tool(
            name="create_board",
            permission=Permission.EDIT,
            whole_account=True,
            title="Create a board",
            description=(
                "Makes a new, empty board (a canvas where items are laid out "
                "in space), first in the list of boards. Only when the user "
                "asks for it or agrees: check list_boards first, and reuse "
                "one that already covers it. edit_board fills it.\n\n"
                'Example: {"title": "Japan trip"}'
            ),
            arguments=CreateBoardArguments,
            schema={"title": {"type": "string", "maxLength": 200}},
            required=["title"],
            run_with=create_board,
        ),
        Tool(
            name="rename_board",
            permission=Permission.EDIT,
            whole_account=True,
            title="Rename a board",
            description=(
                "Changes a board's title. Only when the user asks for it.\n\n"
                'Example: {"board_id": "<id>", "title": "Japan trip, 2027"}'
            ),
            arguments=RenameBoardArguments,
            schema={"board_id": UUID, "title": {"type": "string", "maxLength": 200}},
            required=["board_id", "title"],
            run_with=rename_board,
            idempotent=True,
        ),
        Tool(
            name="edit_board",
            permission=Permission.EDIT,
            whole_account=True,
            title="Edit a board",
            description=(
                "Changes what is on a board and where, as the user does on the "
                "canvas. Read it with get_board first, and pass its revision: "
                "if the board changed since, nothing is saved and you should "
                "read it again. changes are applied in order, each on the "
                "result of the one before, all or none, and saved as one "
                "version of the board, which the user can bring back. Only "
                "when the user asks for it.\n\n"
                "Positions are absolute, in pixels, as get_board gives them: "
                "x to the right, y downwards, the top-left corner. Cards are "
                "about 280 wide and 160 high (links 340, stickies 200 by "
                "200); leave a gap of 24 or more between them.\n\n"
                "The ops:\n"
                "- add_item: puts an existing item (item_id) on the board.\n"
                "- add_sticky: a sticky note with text, on the board only.\n"
                "- add_group: a frame with a title, x, y, w and h.\n"
                "- add_stroke: a pen line through points, [x, y] pairs.\n"
                "- add_edge: connects source and target (node or group ids), "
                "with an optional label; arrow is end (default), none or "
                "both; stroke is solid (default) or dashed.\n"
                "- update: changes a node, group or edge by id: its place "
                "(x, y), size (w, h; null is a card's natural size), group "
                "(null takes it out), text, title, color, width (a pen "
                "line's), or an edge's ends and looks. A group moved takes "
                "what it holds along; a card put in a group keeps its place.\n"
                "- remove: takes a node, group or edge off by id. An item "
                "stays in BrainBro; a card's edges go with it; a group's "
                "cards stay where they are.\n"
                "Cards and stickies without x and y go in a free spot: in "
                "their group, or where the user last looked. group puts a "
                "new card or group inside a group. Adds can set their own id "
                "(letters, digits, - and _) to connect them later in the same "
                "call; the result has the id of what each change added or "
                "changed, in order. Colors are hex, like #3b82f6.\n\n"
                'Example: {"board_id": "<id>", "revision": 7, "changes": ['
                '{"op": "add_group", "id": "days", "title": "Days", "x": 0, '
                '"y": 0, "w": 700, "h": 400}, {"op": "add_sticky", "id": '
                '"tokyo", "text": "Tokyo", "x": 40, "y": 80, "group": "days"}, '
                '{"op": "add_item", "id": "hotel", "item_id": "<id>", "x": '
                '320, "y": 80, "group": "days"}, {"op": "add_edge", "source": '
                '"tokyo", "target": "hotel", "label": "stay"}, {"op": '
                '"update", "id": "n-3f2a", "x": 800, "y": 0}]}'
            ),
            arguments=EditBoardArguments,
            schema={
                "board_id": UUID,
                "revision": {"type": "integer", "minimum": 1},
                "changes": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_CHANGES,
                    "items": BOARD_CHANGE,
                },
            },
            required=["board_id", "changes"],
            run_with=edit_board,
        ),
        Tool(
            name="publish_note",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Publish a note",
            description=(
                "Makes a note public: anyone with its address can read it, "
                "signed in or not, and so can search engines. Only when the "
                "user asks for it or agrees to it, never on your own. It "
                "lives on the user's page on this server, or on their blog "
                "if it is filed in a blog's collection (see list_blogs). "
                "slug is the end of its address; without one it keeps the "
                "one it had, or gets one made from its title. published_at "
                "is the date it shows: give a post moved from another blog "
                "its original date; without one it keeps the date it had, "
                "or gets now. listed false keeps it off its blog, feeds and "
                "search engines. Returns public_url, its address.\n\n"
                'Example: {"id": "<id>", "slug": "trip-plan", "published_at": '
                '"2021-05-03T10:00:00Z"}'
            ),
            arguments=PublishArguments,
            schema={
                "id": UUID,
                "slug": {
                    "type": "string",
                    "maxLength": 80,
                    "description": SLUG_RULE,
                },
                "published_at": PUBLISHED_AT,
                "listed": LISTED,
            },
            required=["id"],
            run_with=publish_note,
            idempotent=True,
        ),
        Tool(
            name="unpublish_note",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Unpublish a note",
            description=(
                "Makes a public note private again: its address stops "
                "working at once. It keeps its slug and page settings for "
                "when it is published again. Only when the user asks for it."
            ),
            arguments=ItemArguments,
            schema={"id": UUID},
            required=["id"],
            run_with=unpublish_note,
            idempotent=True,
        ),
        Tool(
            name="get_page",
            permission=Permission.READ,
            whole_account=True,
            title="Get a note's page settings",
            description=(
                "A published note's page settings, as Page settings in the "
                "app: its slug and address, and the title, description and "
                "image its page shows in search results and shared links. "
                "Empty ones use the defaults listed; preview is what shows "
                'now. image is the src of one of the note\'s images, "none" '
                "for no image, or empty for its first."
            ),
            arguments=ItemArguments,
            schema={"id": UUID},
            required=["id"],
            run_with=get_page,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="update_page",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Update a note's page settings",
            description=(
                "Changes some of a published note's page settings; an empty "
                "title, description or image goes back to its default. A new "
                "slug changes its address, and links to the old one stop "
                "working (on a blog, set_redirects can keep them). "
                "published_at changes the date it shows, and where its blog "
                "lists it. listed false takes it off its blog, feeds and "
                "search engines, at the same address. image is its cover, "
                "shown in shared links and on its blog: one of the note's "
                "images, or a new one that needn't be in its text (bring it "
                "in with import_file, from a URL or a file in this "
                "conversation, and pass its src). Only when the user asks "
                "for it.\n\n"
                'Example: {"id": "<id>", "description": "What we packed for '
                'ten days in Japan."}'
            ),
            arguments=UpdatePageArguments,
            schema={
                "id": UUID,
                "slug": {
                    "type": "string",
                    "maxLength": 80,
                    "description": SLUG_RULE,
                },
                "title": {"type": "string", "maxLength": 200},
                "description": {"type": "string", "maxLength": 300},
                "image": {
                    "type": "string",
                    "description": (
                        "The src of one of the note's images or of an image "
                        'from import_file, "none" for no image, or "" for '
                        "its first image."
                    ),
                },
                "published_at": PUBLISHED_AT,
                "listed": LISTED,
            },
            required=["id"],
            run_with=update_page,
            idempotent=True,
        ),
        Tool(
            name="list_blogs",
            permission=Permission.READ,
            whole_account=True,
            title="List blogs",
            description=(
                "The user's blogs on their own domains: each one's domain, "
                "address, status, the collection whose published notes it "
                "shows, its title, description, links and categories (the "
                "collections right inside its own; create_collection with "
                "parent_id adds one). records are the DNS records the user "
                "adds at their domain provider. status: unverified (records "
                "not checked yet), checking, failed (the TXT record wasn't "
                "found) or verified (serving). pending_domain is the domain "
                "a serving blog is moving to, if any: records are that "
                "domain's, and pending_status says how its check went."
            ),
            arguments=NoArguments,
            schema={},
            run_with=list_blogs,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="create_blog",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Create a blog",
            description=(
                "Sets up a blog on a domain the user owns, showing the "
                "published notes filed in collection_id and the collections "
                "inside it. Only when the user asks for it. It serves "
                "nothing until verified: tell the user to add the records "
                "in the result at their domain provider, then verify_blog. "
                "Without a title it is named after its collection.\n\n"
                'Example: {"domain": "blog.example.com", "collection_id": '
                '"<id>", "title": "Field notes"}'
            ),
            arguments=BlogArguments,
            schema={
                "domain": {"type": "string", "description": "Like blog.example.com."},
                "collection_id": UUID,
                "title": {"type": "string", "maxLength": 120},
                "description": {"type": "string", "maxLength": 300},
                "author": {
                    "type": "string",
                    "maxLength": 80,
                    "description": "Who signs it. Empty: the user's display name.",
                },
                "author_url": {
                    "type": "string",
                    "maxLength": 500,
                    "description": "The author's website, for search engines.",
                },
                "show_author": {
                    "type": "boolean",
                    "description": "The author under its name, on by default.",
                },
                "links": LINKS,
                "powered_by": {
                    "type": "boolean",
                    "description": "A small Powered by BrainBro line, on by default.",
                },
            },
            required=["domain"],
            run_with=create_blog,
        ),
        Tool(
            name="update_blog",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Update a blog",
            description=(
                "Changes some of a blog's settings: the same ones as "
                "create_blog. links replaces all of them. A verified blog's "
                "new domain stays pending and the blog keeps serving at its "
                "current one: tell the user to add the records in the result, "
                "then verify_blog moves it. Sending its current domain calls "
                "the move off. Only when the user asks for it. Blogs are "
                "turned off or removed in the app only."
            ),
            arguments=UpdateBlogArguments,
            schema={
                "id": UUID,
                "domain": {"type": "string"},
                "collection_id": {**UUID, "type": ["string", "null"]},
                "title": {"type": "string", "maxLength": 120},
                "description": {"type": "string", "maxLength": 300},
                "author": {"type": "string", "maxLength": 80},
                "author_url": {"type": "string", "maxLength": 500},
                "show_author": {"type": "boolean"},
                "links": LINKS,
                "powered_by": {"type": "boolean"},
            },
            required=["id"],
            run_with=update_blog,
            idempotent=True,
        ),
        Tool(
            name="verify_blog",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Verify a blog's domain",
            description=(
                "Looks up the blog's TXT record, once the user says they "
                "added its records. verified: it is serving at its url. "
                "failed: the record wasn't found; DNS changes can take a "
                "while to show, so the user can try again later. checking: "
                "the lookup is still running, call list_blogs in a few "
                "seconds to see how it went. A blog already serving stays "
                "verified during the lookup, and stops only if DNS answers "
                "that its record is gone. On a blog moving to a new "
                "domain it checks that one and says so in pending_status; "
                "found, the blog moves there, and until then nothing changes "
                "where it serves."
            ),
            arguments=BlogIdArguments,
            schema={"id": UUID},
            required=["id"],
            run_with=verify_blog,
            idempotent=True,
        ),
        Tool(
            name="list_blog_posts",
            permission=Permission.READ,
            whole_account=True,
            title="List a blog's posts",
            description=(
                "The notes on a blog: those filed in its collection or the "
                "collections inside it, published ones first (newest first), "
                "then drafts (filed there but private). Each has its id, "
                "title, slug, status (published or draft), published_at, url "
                "(its address on the blog's domain, once the blog is "
                "verified) and public_url (where anyone reads it now). Use it "
                "to check what is on a blog, and before moving posts in, so "
                "none is added twice. Page with limit and offset."
            ),
            arguments=BlogPostsArguments,
            schema={"id": UUID, "limit": LIMIT, "offset": OFFSET},
            required=["id"],
            run_with=list_blog_posts,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="set_redirects",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Set a blog's redirects",
            description=(
                "Sends readers of old addresses on a blog's domain to new "
                "ones, for good (HTTP 301), which also tells search engines "
                "a post moved. For posts moved from another blog on the same "
                "domain whose address changed: keeping the old slug needs no "
                "redirect. from_path is the old path (/old-post; a whole URL "
                "is read as its path, without the query); to is a path on "
                "the blog (/new-post) or an http(s) URL. A from_path already "
                "there gets the new to. All or none: one wrong pair saves "
                "nothing. They work once the blog is verified and serving. A "
                "published post's address, the blog's index, /c/ categories, "
                "/rss and /api can't redirect (and a post published later at "
                "a redirected address wins over it). delete_redirects "
                "removes them. Only when the user asks for "
                f"it. Up to {MAX_REDIRECTS} per call.\n\n"
                'Example: {"id": "<blog id>", "redirects": [{"from_path": '
                '"/mi-viaje", "to": "/viaje-a-viena"}]}'
            ),
            arguments=SetRedirectsArguments,
            schema={
                "id": UUID,
                "redirects": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_REDIRECTS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "from_path": {"type": "string", "maxLength": 2048},
                            "to": {"type": "string", "maxLength": 2048},
                        },
                        "required": ["from_path", "to"],
                        "additionalProperties": False,
                    },
                },
            },
            required=["id", "redirects"],
            run_with=set_redirects,
            idempotent=True,
        ),
        Tool(
            name="delete_redirects",
            permission=Permission.PUBLISH,
            whole_account=True,
            title="Delete a blog's redirects",
            description=(
                "Stops old addresses on a blog's domain from sending readers "
                "elsewhere: deletes the redirects at these paths (as "
                "list_redirects shows them; a whole URL is read as its path). "
                "The result says which were deleted and which had none; "
                "deleting again is safe. All or none. For a post moved back "
                "to its old address there is no need: a published post wins "
                "over a redirect at its address. Only when the user asks for "
                f"it. Up to {MAX_REDIRECTS} per call.\n\n"
                'Example: {"id": "<blog id>", "paths": ["/mi-viaje"]}'
            ),
            arguments=DeleteRedirectsArguments,
            schema={
                "id": UUID,
                "paths": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_REDIRECTS,
                    "items": {"type": "string", "maxLength": 2048},
                },
            },
            required=["id", "paths"],
            run_with=remove_redirects,
            idempotent=True,
            destructive=True,
        ),
        Tool(
            name="list_redirects",
            permission=Permission.READ,
            whole_account=True,
            title="List a blog's redirects",
            description=(
                "A blog's redirects, by old path: where each one sends "
                "readers. Page with limit and offset."
            ),
            arguments=ListRedirectsArguments,
            schema={"id": UUID, "limit": LIMIT, "offset": OFFSET},
            required=["id"],
            run_with=list_redirects,
            read_only=True,
            idempotent=True,
        ),
        Tool(
            name="import_file",
            permission=Permission.CAPTURE,
            title="Import a file",
            description=(
                "Downloads a file into BrainBro, as if the user had pasted it "
                "into a note: an image, a video, audio, a PDF or any other "
                "file, from a URL or (url or file, not both) a file in this "
                "conversation, one the user uploaded or you made. A note no "
                "longer depends on the site it came from (when moving posts "
                "from another blog, say). Returns src, its address in "
                "BrainBro, and markdown, how to link it: put that in a note's "
                "Markdown, in place of the old URL if there was one, with "
                "capture or edit_note. Images show, videos and audio play, "
                "other files show as a card to download. An image can also "
                "be a published note's cover without being in its text: pass "
                "its src to update_page as image. A note has to use it within "
                f"{UNUSED_GRACE.days} days, or it is deleted. The same URL or "
                "file asked again gives the same file while no note uses it. "
                "Up to "
                f"{settings.UPLOAD_MAX_SIZE // (1024 * 1024)} MB, images up to "
                f"{MAX_PASTED_SIZE // (1024 * 1024)} MB. Not for web pages: "
                "save those as links with capture.\n\n"
                'Example: {"url": "https://example.com/talk.mp4"}'
            ),
            arguments=ImportFileArguments,
            schema={
                "url": {"type": "string", "format": "uri"},
                "file": CHAT_FILE,
            },
            run_with=import_file,
            meta={"openai/fileParams": ["file"]},
        ),
    ]
}
