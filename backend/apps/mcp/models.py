from datetime import timedelta

from django.db import models
from django.utils import timezone

from apps.accounts.models import ApiToken
from apps.core.models import TimestampedModel
from apps.items.models import Item

# How long a capture's idempotency key is remembered: retries come well
# before that.
CAPTURE_KEY_LIFETIME = timedelta(hours=24)


def capture_keys_since():
    """When the keys still remembered were made, at the earliest."""
    return timezone.now() - CAPTURE_KEY_LIFETIME


class CaptureKey(TimestampedModel):
    """
    The `idempotency_key` a connection sent with `capture`, and the item that
    capture made: the same key again from the same connection gives that item
    back instead of a duplicate. Per connection, so two assistants that pick
    the same key never get each other's item.
    """

    token = models.ForeignKey(ApiToken, on_delete=models.CASCADE)
    key = models.CharField(max_length=255)
    # Empty only while the capture that reserved the key is being saved.
    item = models.ForeignKey(Item, on_delete=models.CASCADE, null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["token", "key"], name="unique_capture_key_per_token"
            )
        ]
