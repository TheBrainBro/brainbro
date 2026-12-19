import re

from django.db import transaction
from django.utils import timezone

from .models import Item, NoteImage
from .note_images import sync_note_images
from .note_links import sync_note_links
from .tasks import fetch_note_images, fetch_note_links, make_note_image_display

# Videos browsers play; any other video is a file to download.
VIDEO_TYPES = {"video/mp4", "video/webm", "video/quicktime", "video/ogg"}
# What an attachment's `src` can end in (see note_images.ATTACHMENT).
EXTENSION = re.compile(r"[a-z0-9]{1,5}")


def sync_images(note):
    """Images and link previews the note now shows, fetched in the background."""
    if sync_note_images(note):
        transaction.on_commit(lambda: fetch_note_images.delay(str(note.id)))
    if sync_note_links(note):
        transaction.on_commit(lambda: fetch_note_links.delay(str(note.id)))


def attachment_kind(upload):
    """How a note shows an upload (see `uploads.inspect_upload`)."""
    if upload.kind == Item.Kind.IMAGE:
        return NoteImage.Kind.IMAGE
    if upload.kind == Item.Kind.AUDIO:
        return NoteImage.Kind.AUDIO
    if upload.mime in VIDEO_TYPES:
        return NoteImage.Kind.VIDEO
    return NoteImage.Kind.FILE


def save_attachment(owner, file, upload, note=None, **metadata):
    """
    Stores `file` as one pasted into a note, `note` or none yet (unused until
    a note saves the link to it). Images get the copy the app shows made in
    the background; other files are ready as they are.
    """
    kind = attachment_kind(upload)
    extension = upload.extension if EXTENSION.fullmatch(upload.extension) else "bin"
    attachment = NoteImage(
        owner=owner,
        note=note,
        source=NoteImage.Source.PASTED,
        kind=kind,
        metadata={**upload.metadata, **metadata},
        unused_since=None if note else timezone.now(),
    )
    if kind != NoteImage.Kind.IMAGE:
        attachment.status = Item.PreviewStatus.READY
    attachment.src = f"attachments/{attachment.id}.{extension}"
    attachment.original.save(f"original.{extension}", file, save=False)
    attachment.save()
    if kind == NoteImage.Kind.IMAGE:
        transaction.on_commit(lambda: make_note_image_display.delay(str(attachment.id)))
    return attachment
