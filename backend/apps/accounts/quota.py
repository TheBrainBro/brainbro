"""
How much each user stores on disk, and the quota that caps it.

Every file kept for a user counts: uploads and their thumbnails, note images,
link previews, avatars, collection and blog images. Exports and vault zips
waiting to be imported don't: they are temporary, and an export must always
be possible, so nobody is kept from taking their data out.

New files a user adds are refused once they don't fit (`check_room`). What
the app makes on its own afterwards (thumbnails, previews, copies of remote
images) is never refused, but counts.

The quota is the profile's own `storage_quota`, or STORAGE_QUOTA for
everyone else, both in MB; empty means no quota.
"""

from django.conf import settings
from django.core.files.storage import default_storage

from apps.items.models import Collection, Item, NoteImage, NoteLink
from apps.public.models import Site

from .models import Profile

# (model, the field pointing at its owner, its file fields).
FILES = [
    (Item, "owner", ["file", "preview_image"]),
    (NoteImage, "owner", ["image", "original"]),
    (NoteLink, "owner", ["image"]),
    (Collection, "owner", ["image"]),
    (Site, "owner", ["avatar", "social_image", "icon"]),
    (Profile, "user", ["avatar"]),
]

MB = 1024 * 1024
GB = 1024 * MB


class QuotaExceeded(Exception):
    def __init__(self, used, quota):
        self.used = used
        self.quota = quota
        super().__init__(quota_message(used, quota))


def quota_message(used, quota):
    left = format_size(max(quota - used, 0))
    return f"Not enough storage left: {left} free of {format_size(quota)}."


def format_size(size):
    if size >= GB:
        return f"{size / GB:.1f} GB".replace(".0 ", " ")
    return f"{round(size / MB)} MB"


def storage_quota(user):
    """The most `user` may store, in bytes, or None for no limit."""
    own = (
        Profile.objects.filter(user=user)
        .values_list("storage_quota", flat=True)
        .first()
    )
    quota = own if own is not None else settings.STORAGE_QUOTA
    return None if quota is None else quota * MB


def storage_used(user):
    """What `user`'s files take on disk, in bytes."""
    used = 0
    for model, owner, fields in FILES:
        # The base manager: what is in the trash is still on disk.
        for names in model._base_manager.filter(**{owner: user}).values_list(*fields):
            used += sum(_size(name) for name in names if name)
    return used


def _size(name):
    try:
        return default_storage.size(name)
    except OSError:
        # Already gone: it takes no room.
        return 0


def _overflow(user, size, freed):
    """(used, quota) when `size` more bytes don't fit, else None."""
    quota = storage_quota(user)
    if quota is None:
        return None
    used = storage_used(user)
    if used - freed + size > quota:
        return used, quota
    return None


def check_room(user, size, freed=0):
    """
    Raises QuotaExceeded unless `size` more bytes fit in `user`'s quota,
    after freeing `freed` (the file a new one replaces).
    """
    overflow = _overflow(user, size, freed)
    if overflow:
        raise QuotaExceeded(*overflow)


def room_error(user, size, freed=0):
    """
    Like `check_room`, but returns the message for the user instead of
    raising, or None when the file fits. API views use it: CodeQL flags any
    exception text sent in a response, even one written for the user.
    """
    overflow = _overflow(user, size, freed)
    return quota_message(*overflow) if overflow else None


def file_size(field):
    """The size of the file in `field`, or 0 if there is none."""
    return _size(field.name) if field else 0


def storage_data(user):
    """What the app shows: bytes used, and the quota (None for no limit)."""
    return {"used": storage_used(user), "quota": storage_quota(user)}
