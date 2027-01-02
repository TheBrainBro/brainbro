import hashlib
import secrets
import uuid

from django.conf import settings
from django.db import models
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from apps.core.models import OwnedModel, TimestampedModel

# Says what a token is when it turns up somewhere it shouldn't.
TOKEN_PREFIX = "brainbro_"


def avatar_path(profile, filename):
    # A fresh name per upload, so a new photo never hits a stale cache.
    return f"avatars/{profile.user_id}/{uuid.uuid4().hex}.webp"


class Profile(TimestampedModel):
    """What the app remembers about a user across devices."""

    class Theme(models.TextChoices):
        LIGHT = "light"
        DARK = "dark"
        # Follows the device's own setting.
        SYSTEM = "system"

    class Language(models.TextChoices):
        ENGLISH = "en"
        SPANISH = "es"
        # Follows the browser's own language.
        SYSTEM = "system"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    # Set the first time the welcome tour is closed, on any device.
    welcome_seen_at = models.DateTimeField(null=True, blank=True)
    sample_content_created_at = models.DateTimeField(null=True, blank=True)
    # The guided tour, on every device: when it last started, the parts done
    # ("loop", then the tracks from its hub) and when it was put away for good
    # (finished, or dismissed from its minimized pill).
    tutorial_started_at = models.DateTimeField(null=True, blank=True)
    tutorial_done = models.JSONField(default=list, blank=True, db_default=[])
    tutorial_closed_at = models.DateTimeField(null=True, blank=True)
    theme = models.CharField(max_length=10, choices=Theme, default=Theme.SYSTEM)
    language = models.CharField(
        max_length=10,
        choices=Language,
        default=Language.SYSTEM,
        db_default=Language.SYSTEM,
    )
    # How the user signs what they publish (apps.public); never the username,
    # which is half of their login. Empty: published notes show no author.
    display_name = models.CharField(
        max_length=80, blank=True, default="", db_default=""
    )
    # The user's public address on the server: their published notes live at
    # `/@<handle>/<slug>`. Given on first publish (see `apps.public.handles`);
    # never the username, for the same reason as `display_name`.
    handle = models.SlugField(max_length=40, unique=True, null=True, blank=True)
    # A square WebP, made from an upload like a collection's image.
    avatar = models.ImageField(upload_to=avatar_path, blank=True, db_default="")
    # The most this user may store, in MB (see `quota`). Empty: the
    # server's STORAGE_QUOTA.
    storage_quota = models.PositiveBigIntegerField(
        null=True,
        blank=True,
        help_text="In MB. Empty: the server's STORAGE_QUOTA.",
    )

    # The newest version of BrainBro the user was told about: running a newer
    # one, the app says it was updated (apps.core.updates). Empty: never set,
    # it is set to the running one without telling.
    seen_version = models.CharField(
        max_length=20, blank=True, default="", db_default=""
    )

    class StarAnswer(models.TextChoices):
        STARRED = "starred"
        LATER = "later"

    # The last time the app asked for a star on GitHub, and what the user
    # chose (apps.accounts.stars). GitHub doesn't say whether a star was
    # given, so "starred" means they chose to.
    star_asked_at = models.DateTimeField(null=True, blank=True)
    star_answer = models.CharField(
        max_length=10,
        choices=StarAnswer.choices,
        blank=True,
        default="",
        db_default="",
    )

    def __str__(self):
        return f"Profile of {self.user}"


@receiver(post_delete, sender=Profile)
def delete_avatar(sender, instance, **kwargs):
    if instance.avatar:
        instance.avatar.delete(save=False)


class Invitation(TimestampedModel):
    """
    A link an admin sends so someone can join: whoever opens it picks a
    username and password. It works once and expires; revoking deletes it.
    Used ones stay, as a record of who joined with which link.
    Only the hash of its token is stored, like `ApiToken`.
    """

    PENDING = "pending"
    ACCEPTED = "accepted"
    EXPIRED = "expired"

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    # Who it's for, so the admin can tell links apart. Never shown to them.
    note = models.CharField(max_length=100, blank=True)
    # Where it was emailed, if it was; the join page fills it in.
    email = models.EmailField(blank=True)
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    # Set when someone joins with it; it can't be used again.
    used_at = models.DateTimeField(null=True, blank=True)
    used_by = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.note or f"Invitation {self.id}"

    @property
    def status(self):
        if self.used_at is not None:
            return self.ACCEPTED
        if self.expires_at <= timezone.now():
            return self.EXPIRED
        return self.PENDING

    @classmethod
    def pending(cls):
        return cls.objects.filter(used_at__isnull=True, expires_at__gt=timezone.now())

    @classmethod
    def issue(cls, created_by, note, lifetime, email=""):
        """A new invitation and its token, which is never stored."""
        token = secrets.token_urlsafe(32)
        invitation = cls.objects.create(
            created_by=created_by,
            note=note,
            email=email,
            token_hash=ApiToken.hash(token),
            expires_at=timezone.now() + lifetime,
        )
        return invitation, token

    @classmethod
    def find(cls, token):
        """The pending invitation with this token, if any."""
        return cls.pending().filter(token_hash=ApiToken.hash(token)).first()


class Permission(models.TextChoices):
    """What a connected assistant may do. Every MCP tool needs one of these."""

    READ = "read", "Read"
    CAPTURE = "capture", "Capture"
    EDIT = "edit", "Edit and organize"
    PUBLISH = "publish", "Publish"
    DELETE = "delete", "Delete"


def all_permissions():
    return list(Permission.values)


class OAuthClient(TimestampedModel):
    """
    An app that connects through "Sign in to BrainBro" (OAuth): ChatGPT, Claude,
    Grok… Apps register themselves (dynamic client registration), so nothing
    here is trusted: the user sees the name and where it sends them back
    before allowing it. Its `id` is the OAuth `client_id`.
    """

    name = models.CharField(max_length=200)
    # Exact URIs it may be sent back to with a code.
    redirect_uris = models.JSONField(default=list)
    # Empty for public clients, which prove themselves with PKCE only.
    secret_hash = models.CharField(max_length=64, blank=True)

    class Meta:
        verbose_name = "OAuth client"
        verbose_name_plural = "OAuth clients"

    def __str__(self):
        return self.name


class AuthorizationCode(OwnedModel):
    """What the user's "Allow" gives the app: swapped once for a token."""

    client = models.ForeignKey(OAuthClient, on_delete=models.CASCADE)
    code_hash = models.CharField(max_length=64, unique=True)
    redirect_uri = models.CharField(max_length=2048)
    # PKCE (S256): only who started the sign-in can use the code.
    code_challenge = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    # What the user allowed; the token gets it.
    permissions = models.JSONField(default=all_permissions)
    collection_ids = models.JSONField(null=True, blank=True)


class ApiToken(OwnedModel):
    """
    What clients outside the web app (MCP, scripts) send as
    `Authorization: Bearer <token>`. Only hashes are stored. Revoking deletes
    it.

    Either a personal token, made in the app and shown once, that never
    expires; or an app connected by signing in (`client`), whose key lasts
    an hour and is renewed with `refresh_hash`, a new pair every time.
    """

    name = models.CharField(max_length=100)
    # The start of the token, to tell tokens apart in the list.
    prefix = models.CharField(max_length=16)
    key_hash = models.CharField(max_length=64, unique=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    client = models.ForeignKey(
        OAuthClient, on_delete=models.CASCADE, null=True, blank=True
    )
    expires_at = models.DateTimeField(null=True, blank=True)
    refresh_hash = models.CharField(max_length=64, unique=True, null=True, blank=True)
    # Which MCP tools it can use. The user picks them for a connected app; a
    # personal token has them all, as it can use the whole API anyway.
    permissions = models.JSONField(default=all_permissions)
    # What it reaches: null is the whole account; a list, only those
    # collections and the ones in them. Ids, not a relation: deleting a
    # collection must never widen a limited token to the whole account.
    collection_ids = models.JSONField(null=True, blank=True)
    # Where a connected app went back to when allowed: what its logo comes
    # from (see `logos`). Empty if that isn't known.
    redirect_host = models.CharField(max_length=255, blank=True)
    # What the client calls itself when it starts talking to the MCP server.
    client_app = models.CharField(max_length=401, blank=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "API token"
        verbose_name_plural = "API tokens"

    def __str__(self):
        return f"{self.name} ({self.prefix}…)"

    @staticmethod
    def hash(key):
        # Tokens are long and random: a fast hash is enough, nothing to guess.
        return hashlib.sha256(key.encode()).hexdigest()

    @staticmethod
    def new_key():
        return f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"

    @classmethod
    def issue(cls, owner, name, client=None, collection_ids=None):
        """A new token and its key, which is never stored."""
        key = cls.new_key()
        token = cls(
            owner=owner, name=name, client=client, collection_ids=collection_ids
        )
        token.set_key(key)
        token.save()
        return token, key

    @property
    def limited(self):
        """Limited to some collections, rather than the whole account."""
        return self.collection_ids is not None

    def set_key(self, key):
        self.prefix = key[: len(TOKEN_PREFIX) + 4]
        self.key_hash = self.hash(key)
