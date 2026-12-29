"""
Publishing a note: it gets a public address, `/@<handle>/<slug>` (or its
blog's, see `apps.public.sites`), that anyone can read while it is
published. The slug is made from its title and can be changed; slugs are
unique among each user's notes, which share their handle's address space.
"""

import re

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.text import slugify

from apps.items.models import Item, NoteImage
from apps.items.note_images import attachment_id
from apps.items.notes import sync_images
from apps.items.titles import note_title

from .handles import public_handle
from .pages import NO_IMAGE

MAX_SLUG = 80
# Words joined by hyphens or periods (`private-chat-v1.2.1`, `time.is`): never
# one at either end or two in a row, so never `.`, `..` or a hidden file.
SLUG = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
# What a slug in a URL looks like, for the routes: the lookup is the exact check.
# Underscores too: addresses suggested before 1.5.0 kept them (`my_note-title`).
SLUG_PATH = r"[a-z0-9._-]+"
SLUG_RULE = (
    "Use lowercase letters, numbers, hyphens and periods, starting and ending "
    "with a letter or number."
)


class SlugTaken(Exception):
    pass


class NotPublished(Exception):
    """Its date is a published note's only: setting one would publish it."""


class UnknownImage(Exception):
    """The page's image is none of the note's images, nor a free upload."""


def can_be_page_image(note, src):
    """
    Whether `src` can be the note's page image: one of its images, in its
    text or not, or an image its owner uploaded that no other note uses (an
    assistant's `import_file`, or one uploaded in the page settings).
    """
    if src in ("", NO_IMAGE):
        return True
    images = NoteImage.objects.filter(owner_id=note.owner_id, kind=NoteImage.Kind.IMAGE)
    if images.filter(note=note, src=src).exists():
        return True
    upload = attachment_id(src)
    return bool(upload) and (
        images.filter(id=upload, src=src, source=NoteImage.Source.PASTED)
        .filter(Q(note__isnull=True) | Q(unused_since__isnull=False))
        .exists()
    )


# A blog's own pages at the root of its domain, next to its notes, and the
# icon browsers ask every site for.
RESERVED_SLUGS = {"rss", "sitemap.xml", "robots.txt", "favicon.ico"}


def is_valid_slug(slug):
    return (
        len(slug) <= MAX_SLUG
        and bool(SLUG.fullmatch(slug))
        and slug not in RESERVED_SLUGS
    )


def owner_slugs(note):
    """
    The slugs of its owner's other notes, those in the trash included: they
    keep theirs, for when they are restored and published again.
    """
    return Item.everything.filter(owner_id=note.owner_id).exclude(pk=note.pk)


def suggested_slug(note):
    """Its title as an address (`Trip plan` is `trip-plan`), free among its owner's."""
    title = note.title or note_title(note.body)
    # `slugify` keeps underscores, which a slug can't have: hyphens instead.
    base = re.sub(r"[_-]+", "-", slugify(title))[:MAX_SLUG].strip("-") or "note"
    taken = set(
        owner_slugs(note)
        .filter(public_slug__startswith=base)
        .values_list("public_slug", flat=True)
    )
    taken |= RESERVED_SLUGS
    slug, number = base, 1
    while slug in taken:
        number += 1
        suffix = f"-{number}"
        slug = base[: MAX_SLUG - len(suffix)].strip("-") + suffix
    return slug


def publish(note, slug=None, published_at=None, listed=None):
    """
    Publishes `note` at `slug`, or at the one it had, or at one made from its
    title. Raises SlugTaken if another of its owner's notes has that slug.
    `published_at` is the date it shows, and its blog sorts by (one moved
    from elsewhere keeps its own); otherwise the one it had, or now.
    `listed=False` makes it unlisted; without it, it stays as it was.
    """
    if slug is None:
        slug = note.public_slug or suggested_slug(note)
    elif owner_slugs(note).filter(public_slug=slug).exists():
        raise SlugTaken
    # Its address starts with the owner's handle.
    public_handle(note.owner_id)
    note.public_slug = slug
    note.published_at = published_at or note.published_at or timezone.now()
    if listed is not None:
        note.public_listed = listed
    try:
        # Another note may take the slug in between.
        with transaction.atomic():
            note.save(
                update_fields=[
                    "public_slug",
                    "published_at",
                    "public_listed",
                    "updated_at",
                ]
            )
    except IntegrityError:
        raise SlugTaken from None
    return note


PAGE_FIELDS = {
    "title": "public_title",
    "description": "public_description",
    "image": "public_image",
    "listed": "public_listed",
}


def save_page(note, changes):
    """
    Saves the page settings in `changes` (`slug`, `title`, `description`,
    `image`, `listed`, `published_at`); empty ones go back to their default. Raises
    SlugTaken if another of its owner's notes has the slug, NotPublished
    for a date on a note that isn't public, and UnknownImage for an image it
    can't use (see `can_be_page_image`). A new image the note takes as its
    own; the one it replaces, outside its text, it lets go.
    """
    image_changed = "image" in changes and changes["image"] != note.public_image
    if image_changed and not can_be_page_image(note, changes["image"]):
        raise UnknownImage
    fields = []
    if "published_at" in changes:
        if note.published_at is None:
            raise NotPublished
        note.published_at = changes["published_at"]
        fields.append("published_at")
    if "slug" in changes and changes["slug"] != note.public_slug:
        if owner_slugs(note).filter(public_slug=changes["slug"]).exists():
            raise SlugTaken
        note.public_slug = changes["slug"]
        fields.append("public_slug")
    for name, field in PAGE_FIELDS.items():
        if name in changes:
            setattr(note, field, changes[name])
            fields.append(field)
    try:
        with transaction.atomic():
            note.save(update_fields=[*fields, "updated_at"])
            if image_changed:
                sync_images(note)
    except IntegrityError:
        raise SlugTaken from None
    return note


def unpublish(note):
    """Takes the note down. It keeps its slug for when it is published again."""
    note.published_at = None
    note.save(update_fields=["published_at", "updated_at"])
    return note
