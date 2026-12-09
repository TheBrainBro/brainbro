"""
Publishing a note: it gets a public address, `/@<handle>/<slug>` (or its
blog's, see `apps.public.sites`), that anyone can read while it is
published. The slug is made from its title and can be changed; slugs are
unique among each user's notes, which share their handle's address space.
"""

import re

from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify

from apps.items.models import Item
from apps.items.titles import note_title

from .handles import public_handle

MAX_SLUG = 80
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class SlugTaken(Exception):
    pass


class NotPublished(Exception):
    """Its date is a published note's only: setting one would publish it."""


# A blog's own pages, at the root of its domain next to its notes.
RESERVED_SLUGS = {"rss"}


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
    base = slugify(title)[:MAX_SLUG].strip("-") or "note"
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
    SlugTaken if another of its owner's notes has the slug, and NotPublished
    for a date on a note that isn't public.
    """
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
    except IntegrityError:
        raise SlugTaken from None
    return note


def unpublish(note):
    """Takes the note down. It keeps its slug for when it is published again."""
    note.published_at = None
    note.save(update_fields=["published_at", "updated_at"])
    return note
