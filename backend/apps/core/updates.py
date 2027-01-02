"""
New versions: the server asks GitHub now and then for the newest release
(unless UPDATE_CHECK is off), so admins see when there is one. On Umbrel
(UPDATE_SOURCE=umbrel) it asks for the version the app store offers instead,
which comes out after the release.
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
# The Umbrel app as the store offers it: umbrelOS reads the app store from
# this repository's default branch.
UMBREL_APP = (
    "https://raw.githubusercontent.com/TheBrainBro/brainbro-umbrel-app"
    "/main/brainbro-app/umbrel-app.yml"
)
_UMBREL_VERSION = re.compile(r"""^version:\s*["']?([^"'\s]+)""", re.MULTILINE)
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
    ask = _umbrel_version if settings.UPDATE_SOURCE == "umbrel" else _release_tag
    try:
        text = ask()
    except (requests.RequestException, ValueError) as exc:
        logger.info("Update check failed: %s", exc)
        return
    version = parse_version(text)
    if version is None:
        logger.info("Update check: unreadable version %r", text)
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


def _get(url, headers=None):
    response = requests.get(
        url,
        headers={"User-Agent": f"BrainBro/{settings.APP_VERSION}", **(headers or {})},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    return response


def _release_tag():
    """The tag of the newest release, like `v1.4.0`."""
    release = _get(
        LATEST_RELEASE,
        {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    ).json()
    return release.get("tag_name") if isinstance(release, dict) else None


def _umbrel_version():
    """The version in the Umbrel app's manifest, like `1.4.0`."""
    match = _UMBREL_VERSION.search(_get(UMBREL_APP).text)
    return match.group(1) if match else None


def available():
    """
    `{"version", "url", "source"}` of a newer release than the one running,
    for admins; None without one, or with the check off. `source` is where
    it comes from, `github` or `umbrel`, where the app store installs it.
    """
    if not settings.UPDATE_CHECK:
        return None
    try:
        row = ServerSettings.objects.only("latest_version", "latest_url").first()
    except DatabaseError:
        return None
    if not row or not is_newer(row.latest_version, settings.APP_VERSION):
        return None
    return {
        "version": row.latest_version,
        "url": row.latest_url,
        "source": settings.UPDATE_SOURCE,
    }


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
