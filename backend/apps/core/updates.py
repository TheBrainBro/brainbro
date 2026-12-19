"""
New versions: the server asks GitHub now and then for the newest release
(unless UPDATE_CHECK is off, as on Umbrel), so admins see when there is one.
After an update, each user is told once what version they now have, with a
link to what changed.

Only the release's version and page are kept; nothing about the server is
sent besides the request itself.
"""

import logging
import re
from datetime import timedelta

import requests
from django.conf import settings
from django.db import DatabaseError
from django.utils import timezone

from .models import ServerSettings

logger = logging.getLogger(__name__)

REPOSITORY = "TheBrainBro/brainbro"
# https://docs.github.com/en/rest/releases/releases#get-the-latest-release:
# the newest published release that is not a draft or a prerelease.
LATEST_RELEASE = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
CHECK_EVERY = timedelta(hours=12)
TIMEOUT = 10
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def parse_version(text):
    """`1.4.0` or `v1.4.0` as `(1, 4, 0)`; None for anything else."""
    match = _VERSION.fullmatch((text or "").strip())
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(version, than):
    """Whether `version` is a later release than `than`; False if one is unreadable."""
    new, old = parse_version(version), parse_version(than)
    return bool(new and old and new > old)


def release_url(version):
    """The page of a release, what changed in it."""
    return f"{RELEASES}/tag/v{version}"


def check():
    """
    Ask GitHub for the newest release and keep its version, unless the
    check is off or the last answer is recent. Failures are left for the
    next run.
    """
    if not settings.UPDATE_CHECK:
        return
    row = ServerSettings.objects.first()
    now = timezone.now()
    if row and row.update_checked_at and now - row.update_checked_at < CHECK_EVERY:
        return
    try:
        response = requests.get(
            LATEST_RELEASE,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": f"BrainBro/{settings.APP_VERSION}",
            },
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        release = response.json()
    except (requests.RequestException, ValueError) as exc:
        logger.info("Update check failed: %s", exc)
        return
    tag = release.get("tag_name") if isinstance(release, dict) else None
    version = parse_version(tag)
    if version is None:
        logger.info("Update check: unreadable release tag %r", tag)
        return
    latest = ".".join(map(str, version))
    ServerSettings.objects.update_or_create(
        singleton=True,
        defaults={
            "latest_version": latest,
            "latest_url": release_url(latest),
            "update_checked_at": now,
        },
    )


def available():
    """
    `{"version", "url"}` of a newer release than the one running, for
    admins; None without one, or with the check off.
    """
    if not settings.UPDATE_CHECK:
        return None
    try:
        row = ServerSettings.objects.only("latest_version", "latest_url").first()
    except DatabaseError:
        return None
    if not row or not is_newer(row.latest_version, settings.APP_VERSION):
        return None
    return {"version": row.latest_version, "url": row.latest_url}


def updated_to(profile):
    """
    The version running, with its page, if the user hasn't been told about
    it yet; None otherwise. A user never told anything (new, or from before
    this) starts at the running version, without being told.
    """
    current = settings.APP_VERSION
    if not profile.seen_version:
        profile.seen_version = current
        profile.save(update_fields=["seen_version", "updated_at"])
        return None
    if not is_newer(current, profile.seen_version):
        return None
    return {"version": current, "url": release_url(current)}


def mark_seen(profile):
    """The user was told about the running version."""
    profile.seen_version = settings.APP_VERSION
    profile.save(update_fields=["seen_version", "updated_at"])
