"""
Asking for a star on GitHub: once someone has used BrainBro for a while, the
app asks, right after telling them about an update (the frontend decides
that moment). Someone who chose to star is never asked again; anyone else
not for a few months.
"""

from datetime import timedelta

from django.utils import timezone

from apps.items.models import Item

from .models import Profile

# How long someone has had an account before they're asked.
SETTLED = timedelta(days=7)
# How many things they've saved themselves (sample content doesn't count).
SAVED = 10
# How long before someone who said "maybe later" is asked again.
AGAIN = timedelta(days=120)


def should_ask(user, profile):
    """Whether the app may ask this user for a star."""
    now = timezone.now()
    if profile is None or now - user.date_joined < SETTLED:
        return False
    if profile.star_answer == Profile.StarAnswer.STARRED:
        return False
    if profile.star_asked_at and now - profile.star_asked_at < AGAIN:
        return False
    return Item.objects.filter(owner=user, is_sample=False)[:SAVED].count() >= SAVED


def answer(profile, choice):
    """Keep what the user chose, and when."""
    profile.star_answer = choice
    profile.star_asked_at = timezone.now()
    profile.save(update_fields=["star_answer", "star_asked_at", "updated_at"])
