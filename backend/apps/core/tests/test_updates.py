from datetime import timedelta

import pytest
import requests
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.accounts.models import Profile
from apps.core import updates
from apps.core.models import ServerSettings
from apps.core.tasks import check_for_updates

SESSION = "/api/auth/session/"


class FakeResponse:
    def __init__(self, data, status=200):
        self.data = data
        self.status = status
        self.text = data if isinstance(data, str) else ""

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(f"{self.status}")

    def json(self):
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


@pytest.fixture(autouse=True)
def running(settings):
    settings.APP_VERSION = "1.3.0"
    settings.UPDATE_CHECK = True
    settings.UPDATE_SOURCE = "github"


@pytest.fixture
def github(monkeypatch):
    calls = []
    answer = {"value": FakeResponse({"tag_name": "v1.4.0"})}

    def get(url, **kwargs):
        calls.append((url, kwargs))
        if isinstance(answer["value"], Exception):
            raise answer["value"]
        return answer["value"]

    monkeypatch.setattr(updates.requests, "get", get)
    github = type("GitHub", (), {})()
    github.calls = calls
    github.answer = lambda value: answer.__setitem__("value", value)
    return github


@pytest.fixture
def admin(db):
    return get_user_model().objects.create_user(
        username="admin", password="pw", is_staff=True
    )


def session(client, user):
    client.force_login(user)
    return client.get(SESSION).json()


@pytest.mark.parametrize(
    "version, than, newer",
    [
        ("1.4.0", "1.3.0", True),
        ("v1.10.0", "1.9.2", True),
        ("2.0.0", "1.99.99", True),
        ("1.3.0", "1.3.0", False),
        ("1.2.9", "1.3.0", False),
        ("1.4.0-rc.1", "1.3.0", False),
        ("latest", "1.3.0", False),
        ("", "1.3.0", False),
        ("1.4.0", "", False),
    ],
)
def test_is_newer(version, than, newer):
    assert updates.is_newer(version, than) is newer


def test_the_check_keeps_the_newest_release(db, github):
    check_for_updates()

    row = ServerSettings.objects.get()
    assert (row.latest_version, row.latest_url) == (
        "1.4.0",
        "https://github.com/TheBrainBro/brainbro/releases/tag/v1.4.0",
    )
    assert row.update_checked_at is not None
    url, kwargs = github.calls[0]
    assert url == "https://api.github.com/repos/TheBrainBro/brainbro/releases/latest"
    assert kwargs["headers"]["User-Agent"] == "BrainBro/1.3.0"
    assert kwargs["timeout"]


def test_the_check_asks_again_only_after_a_while(db, github):
    check_for_updates()
    check_for_updates()
    assert len(github.calls) == 1

    ServerSettings.objects.update(
        update_checked_at=timezone.now() - timedelta(hours=13)
    )
    github.answer(FakeResponse({"tag_name": "v1.5.0"}))
    check_for_updates()
    assert len(github.calls) == 2
    assert ServerSettings.objects.get().latest_version == "1.5.0"


def test_the_check_keeps_the_other_server_settings(db, github):
    ServerSettings.objects.create(public_url="https://brain.example.com")
    check_for_updates()
    row = ServerSettings.objects.get()
    assert row.public_url == "https://brain.example.com"
    assert row.latest_version == "1.4.0"


@pytest.mark.parametrize(
    "answer",
    [
        requests.ConnectionError("offline"),
        FakeResponse({"message": "rate limited"}, status=403),
        FakeResponse(ValueError("not json")),
        FakeResponse({"tag_name": "nightly"}),
        FakeResponse(["not", "a", "release"]),
    ],
)
def test_a_failed_check_keeps_nothing_and_tries_again(db, github, answer):
    github.answer(answer)
    check_for_updates()
    assert not ServerSettings.objects.exists()

    github.answer(FakeResponse({"tag_name": "v1.4.0"}))
    check_for_updates()
    assert ServerSettings.objects.get().latest_version == "1.4.0"


def test_the_check_can_be_off(db, github, settings):
    settings.UPDATE_CHECK = False
    check_for_updates()
    assert github.calls == []
    assert not ServerSettings.objects.exists()


def test_admins_see_a_newer_release(client, admin, github):
    check_for_updates()
    assert session(client, admin)["update_available"] == {
        "version": "1.4.0",
        "url": "https://github.com/TheBrainBro/brainbro/releases/tag/v1.4.0",
        "source": "github",
    }


UMBREL_APP = """manifestVersion: 1.1
id: brainbro-app
name: BrainBro
version: "1.4.0"
dependencies: []
"""


def test_on_umbrel_the_check_reads_the_app_store(db, github, settings):
    settings.UPDATE_SOURCE = "umbrel"
    github.answer(FakeResponse(UMBREL_APP))
    check_for_updates()

    row = ServerSettings.objects.get()
    assert (row.latest_version, row.latest_url) == (
        "1.4.0",
        "https://github.com/TheBrainBro/brainbro/releases/tag/v1.4.0",
    )
    url, kwargs = github.calls[0]
    assert url == (
        "https://raw.githubusercontent.com/TheBrainBro/brainbro-umbrel-app"
        "/main/brainbro-app/umbrel-app.yml"
    )
    assert kwargs["headers"]["User-Agent"] == "BrainBro/1.3.0"


@pytest.mark.parametrize(
    "answer",
    [
        FakeResponse("id: brainbro-app\nname: BrainBro\n"),
        FakeResponse("  version: 1.4.0\n"),  # not the app's own version
        FakeResponse("version: latest\n"),
        FakeResponse("Not Found", status=404),
    ],
)
def test_on_umbrel_an_unreadable_store_keeps_nothing(db, github, settings, answer):
    settings.UPDATE_SOURCE = "umbrel"
    github.answer(answer)
    check_for_updates()
    assert not ServerSettings.objects.exists()


def test_on_umbrel_admins_are_sent_to_the_app_store(client, admin, github, settings):
    settings.UPDATE_SOURCE = "umbrel"
    github.answer(FakeResponse(UMBREL_APP))
    check_for_updates()
    assert session(client, admin)["update_available"]["source"] == "umbrel"


def test_other_users_never_see_it(client, user, github):
    check_for_updates()
    assert session(client, user)["update_available"] is None


@pytest.mark.parametrize("latest", ["1.3.0", "1.2.0", ""])
def test_nothing_shows_without_a_newer_release(client, admin, latest):
    ServerSettings.objects.create(latest_version=latest)
    assert session(client, admin)["update_available"] is None


def test_nothing_shows_once_the_check_is_off(client, admin, settings):
    ServerSettings.objects.create(latest_version="1.4.0", latest_url="https://x")
    settings.UPDATE_CHECK = False
    assert session(client, admin)["update_available"] is None


def test_a_user_is_told_once_about_an_update(client, user, settings):
    Profile.objects.create(user=user, seen_version="1.2.0")

    data = session(client, user)
    assert data["version"] == "1.3.0"
    assert data["updated_to"] == {
        "version": "1.3.0",
        "url": "https://github.com/TheBrainBro/brainbro/releases/tag/v1.3.0",
    }

    response = client.post("/api/auth/version-seen/")
    assert response.status_code == 204
    assert Profile.objects.get(user=user).seen_version == "1.3.0"
    assert session(client, user)["updated_to"] is None


def test_new_users_are_not_told(client, user):
    assert session(client, user)["updated_to"] is None  # no profile yet

    Profile.objects.create(user=user)
    assert session(client, user)["updated_to"] is None
    # From now on, the running version is the one they know.
    assert Profile.objects.get(user=user).seen_version == "1.3.0"


def test_going_back_to_an_older_version_says_nothing(client, user):
    Profile.objects.create(user=user, seen_version="1.4.0")
    assert session(client, user)["updated_to"] is None


def test_marking_it_seen_needs_a_session(client, db):
    assert client.post("/api/auth/version-seen/").status_code == 403
