"""
Which logo a connected assistant gets. Never from the name it registers with,
which any app can make up: from the address it goes back to when signing in,
because the sign-in code only ever goes there, so an impostor can't get in
under someone else's address. Empty means the generic icon.
"""

import re
from urllib.parse import urlsplit

BY_HOST = {
    "claude.ai": "claude",
    "claude.com": "claude",
    "chatgpt.com": "chatgpt",
    "grok.com": "grok",
    "www.cursor.com": "cursor",
}

GROK_BOT = "grokbot"
GROK_BOT_NAME = "Grok Bot"

HERMES = "hermes"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def words(name):
    return re.sub(r"[^a-z]", "", name.lower())


def is_local(host):
    """Whether `host` (with its port) is this same computer."""
    return urlsplit(f"//{host}").hostname in LOCAL_HOSTS


def app_logo(host, name):
    """
    The logo of an app that goes back to `host` and registered as `name`.
    A local address names nobody, so there an app's name is believed: a
    website that claims it gains nothing, the code only reaches the user's
    own computer.
    """
    if host in BY_HOST:
        return BY_HOST[host]
    if is_local(host) and words(name) == "hermesagent":
        return HERMES
    return ""


def token_logo(token):
    """
    The logo of a connection (an `ApiToken`). Grok Bot connects through
    Cursor's address, so only there is its own word about what it is believed.
    """
    name = token.client.name if token.client_id else ""
    logo = app_logo(token.redirect_host, name)
    if logo == "cursor" and GROK_BOT in words(token.client_app):
        return GROK_BOT
    return logo
