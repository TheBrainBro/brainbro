"""
What a message sent or forwarded to the bot becomes: the same items a paste
or a drop would make, in the inbox.

- Text: one URL alone becomes a link, anything else a note. Links hidden
  under text (`text_link`) are kept as Markdown links.
- Rich messages (headings, lists, tables…) become notes too, see `rich`, with
  their photos inside. Other files in them become items of their own.
- Photos become images, and files, audio and voice messages become image,
  audio or file items (detected by content, like any upload), with the
  caption as their text. Photos sent
  together (an album on Telegram) become an album.
- Stickers become images, or files when animated.
- Locations, venues, contacts, polls and checklists become notes.
- Anything else (dice, games, stories…) can't be kept.
"""

import mimetypes
from urllib.parse import urlencode

from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.quota import check_room
from apps.items.capture import infer_item_fields
from apps.items.models import Item, NoteImage
from apps.items.tasks import make_note_image_display
from apps.items.uploads import UploadTooLarge, inspect_upload
from apps.items.views import capture_text, create_upload_item, enqueue_preview

from . import bot
from .rich import escape, rich_markdown

# Message fields that carry a file, and the name one gets without its own.
FILE_FIELDS = {
    "document": "file",
    "video": "video",
    "audio": "audio",
    "animation": "animation",
    "voice": "voice message",
    "video_note": "video message",
}

MAPS_URL = "https://www.google.com/maps/search/"


class Unsupported(ValueError):
    pass


def save_message(owner, message):
    """The item made from `message`, created in the inbox."""
    caption = _markdown(message.get("caption", ""), message.get("caption_entities"))
    if rich := message.get("rich_message"):
        return _save_rich(owner, rich)
    if photos := message.get("photo"):
        data = _download_photo(photos)
        return _upload(owner, message, data, "photo.jpg", caption)
    if sticker := message.get("sticker"):
        data = bot.download(sticker["file_id"], sticker.get("file_size"))
        return _upload(owner, message, data, _sticker_name(sticker), caption)
    for field, note in NOTES.items():
        if content := message.get(field):
            return _save_note(owner, *note(content))
    for field, fallback in FILE_FIELDS.items():
        if file := message.get(field):
            data = bot.download(file["file_id"], file.get("file_size"))
            return _upload(owner, message, data, _filename(file, fallback), caption)
    text = _markdown(message.get("text", ""), message.get("entities"))
    if text.strip():
        with transaction.atomic():
            item = Item.objects.create(owner=owner, **infer_item_fields(text))
            if item.kind == Item.Kind.LINK:
                item.preview_status = Item.PreviewStatus.PENDING
                item.save(update_fields=["preview_status"])
                enqueue_preview(item)
        return item
    raise Unsupported


def _sticker_name(sticker):
    if sticker.get("is_animated"):
        return "sticker.tgs"
    if sticker.get("is_video"):
        return "sticker.webm"
    return "sticker.webp"


def _save_note(owner, title, body):
    return Item.objects.create(
        owner=owner, kind=Item.Kind.NOTE, title=title[:500], body=body
    )


def _map_link(query, place_id=None):
    params = {"api": 1, "query": query}
    if place_id:
        params["query_place_id"] = place_id
    return f"{MAPS_URL}?{urlencode(params)}"


def _location(location):
    point = f"{location['latitude']}, {location['longitude']}"
    return "Location", f"[{point}]({_map_link(point)})"


def _venue(venue):
    title = venue.get("title", "")
    address = venue.get("address", "")
    # By name and address the map shows the place, not just a point.
    query = ", ".join(filter(None, [title, address]))
    link = _map_link(query, venue.get("google_place_id"))
    body = "\n\n".join(
        filter(None, [escape(address), f"[Open in Google Maps]({link})"])
    )
    return title or "Location", body


def _contact(contact):
    name = " ".join(filter(None, [contact.get("first_name"), contact.get("last_name")]))
    return name or "Contact", escape(contact.get("phone_number", ""))


def _poll(poll):
    correct = set(poll.get("correct_option_ids") or [])
    lines = [
        f"- {escape(option.get('text', ''))}"
        + (" (correct answer)" if index in correct else "")
        for index, option in enumerate(poll.get("options", []))
    ]
    if explanation := poll.get("explanation"):
        lines += ["", escape(explanation)]
    return poll.get("question", "") or "Poll", "\n".join(lines)


def _checklist(checklist):
    lines = [
        f"- [{'x' if task.get('completion_date') else ' '}] "
        f"{escape(task.get('text', ''))}"
        for task in checklist.get("tasks", [])
    ]
    return checklist.get("title", "") or "Checklist", "\n".join(lines)


# Messages that become a note, by field: a venue also has a location.
NOTES = {
    "venue": _venue,
    "location": _location,
    "contact": _contact,
    "poll": _poll,
    "checklist": _checklist,
}


class _RichMedia:
    """Keeps the media of a rich message: see `rich_markdown`."""

    def __init__(self, owner):
        self.owner = owner
        # Saved with the note, once the whole message has been read.
        self.files = []

    def photo(self, sizes):
        return _note_photo(self.owner, sizes)

    def file(self, file, fallback):
        name = _filename(file, fallback)
        try:
            data = bot.download(file["file_id"], file.get("file_size"))
            self.files.append(_inspect(data, name))
        except bot.FileTooLarge:
            # The rest of the message is still worth keeping.
            return f"{name} (too large to save, left on Telegram)"
        return name


def _save_rich(owner, message):
    media = _RichMedia(owner)
    text = rich_markdown(message, media)
    if not text.strip():
        raise Unsupported
    if media.files:
        check_room(owner, sum(file.size for file, _ in media.files))
    with transaction.atomic():
        for file, upload in media.files:
            item = create_upload_item(owner, file, upload)
            if item.preview_status == Item.PreviewStatus.PENDING:
                enqueue_preview(item)
        return capture_text(owner, text)


def _download_photo(sizes):
    largest = max(sizes, key=lambda size: size.get("width", 0) * size.get("height", 0))
    return bot.download(largest["file_id"], largest.get("file_size"))


def _note_photo(owner, sizes):
    """Stores a photo as one pasted into a note; the `src` the note links."""
    file = ContentFile(_download_photo(sizes), name="photo.jpg")
    upload = inspect_upload(file)
    check_room(owner, file.size)
    # Unused until the note that links it is saved.
    image = NoteImage(
        owner=owner,
        source=NoteImage.Source.PASTED,
        metadata=upload.metadata,
        unused_since=timezone.now(),
    )
    image.src = f"attachments/{image.id}.{upload.extension}"
    image.original.save(f"original.{upload.extension}", file, save=False)
    image.save()
    transaction.on_commit(lambda: make_note_image_display.delay(str(image.id)))
    return image.src


def _inspect(data, filename):
    file = ContentFile(data, name=filename)
    try:
        return file, inspect_upload(file)
    except UploadTooLarge:
        raise bot.FileTooLarge from None


def _upload(owner, message, data, filename, caption):
    file, upload = _inspect(data, filename)
    check_room(owner, file.size)
    with transaction.atomic():
        item = create_upload_item(owner, file, upload)
        fields = []
        if caption:
            item.body = caption
            fields.append("body")
        if group := message.get("media_group_id"):
            # Grouped into an album once the rest have arrived (see tasks).
            item.metadata["telegram_media_group"] = group
            item.metadata["telegram_message_id"] = message.get("message_id", 0)
            fields.append("metadata")
        if fields:
            item.save(update_fields=fields)
        if item.preview_status == Item.PreviewStatus.PENDING:
            enqueue_preview(item)
    return item


def _filename(file, fallback):
    if name := file.get("file_name"):
        return name
    extension = mimetypes.guess_extension(file.get("mime_type", "")) or ""
    return f"{fallback}{extension}"


def _markdown(text, entities):
    """`text` with its `text_link` entities as Markdown links."""
    links = sorted(
        (
            entity
            for entity in entities or []
            if entity.get("type") == "text_link" and entity.get("url")
        ),
        key=lambda entity: entity["offset"],
    )
    if not links:
        return text
    # Entity offsets count UTF-16 code units.
    units = text.encode("utf-16-le")
    parts, position = [], 0
    for link in links:
        start = link["offset"] * 2
        end = start + link["length"] * 2
        if start < position or end > len(units):
            continue
        parts.append(units[position:start].decode("utf-16-le"))
        label = units[start:end].decode("utf-16-le")
        label = label.replace("[", r"\[").replace("]", r"\]")
        url = link["url"]
        if any(c in url for c in " ()"):
            url = f"<{url}>"
        parts.append(f"[{label}]({url})")
        position = end
    parts.append(units[position:].decode("utf-16-le"))
    return "".join(parts)
