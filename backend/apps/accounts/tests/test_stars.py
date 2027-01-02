from datetime import timedelta

import pytest
from django.utils import timezone

from apps.accounts import stars
from apps.accounts.models import Profile
from apps.items.models import Item

SESSION = "/api/auth/session/"
STAR = "/api/auth/star/"


def ask_for_star(client, user):
    client.force_login(user)
    return client.get(SESSION).json()["ask_for_star"]


def save(user, count, **fields):
    for n in range(count):
        Item.objects.create(owner=user, kind="note", body=f"note {n}", **fields)


@pytest.fixture
def settled(user):
    """A user who has had BrainBro for a while and saved enough to be asked."""
    user.date_joined = timezone.now() - stars.SETTLED - timedelta(hours=1)
    user.save(update_fields=["date_joined"])
    Profile.objects.create(user=user)
    save(user, stars.SAVED)
    return user


def test_someone_settled_in_is_asked(client, settled):
    assert ask_for_star(client, settled) is True


def test_a_new_account_is_not_asked(client, user):
    Profile.objects.create(user=user)
    save(user, stars.SAVED)
    assert ask_for_star(client, user) is False


def test_without_enough_saved_they_are_not_asked(client, settled):
    Item.objects.filter(owner=settled).first().delete()
    assert ask_for_star(client, settled) is False


def test_sample_content_does_not_count(client, settled):
    Item.objects.filter(owner=settled).update(is_sample=True)
    assert ask_for_star(client, settled) is False


def test_someone_who_starred_is_never_asked_again(client, settled):
    client.force_login(settled)
    assert client.post(STAR, {"answer": "starred"}).status_code == 204
    Profile.objects.filter(user=settled).update(
        star_asked_at=timezone.now() - stars.AGAIN - timedelta(days=1)
    )
    assert ask_for_star(client, settled) is False


def test_not_now_waits_a_few_months(client, settled):
    client.force_login(settled)
    assert client.post(STAR, {"answer": "later"}).status_code == 204
    profile = Profile.objects.get(user=settled)
    assert profile.star_answer == "later"
    assert profile.star_asked_at is not None
    assert ask_for_star(client, settled) is False

    profile.star_asked_at = timezone.now() - stars.AGAIN - timedelta(days=1)
    profile.save(update_fields=["star_asked_at"])
    assert ask_for_star(client, settled) is True


def test_an_unknown_answer_is_refused(client, settled):
    client.force_login(settled)
    assert client.post(STAR, {"answer": "maybe"}).status_code == 400
    assert Profile.objects.get(user=settled).star_asked_at is None


def test_answering_needs_a_session(client, db):
    assert client.post(STAR, {"answer": "later"}).status_code == 403
