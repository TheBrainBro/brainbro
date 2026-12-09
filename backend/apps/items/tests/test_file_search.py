import importlib
import signal
from unittest.mock import Mock

import psycopg
import pytest
from django.apps import apps as django_apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.core.models import ServerSettings
from apps.items import content_index, file_search, indexer_gate
from apps.items.models import FileIndex, Item, ItemPassage
from apps.items.tasks import index_upload, sweep_uploads

URL = "/api/server/file-search/"


@pytest.fixture(autouse=True)
def extractor(settings):
    settings.EXTRACTOR_URL = "http://extractor.test"


@pytest.fixture
def admin(django_user_model):
    client = Client()
    client.force_login(
        django_user_model.objects.create_user(
            username="admin", password="pw", is_staff=True
        )
    )
    return client


def upload(user, filename="test.pdf", mime="application/pdf"):
    return Item.objects.create(
        kind=Item.Kind.FILE,
        owner=user,
        file=f"uploads/{filename}",
        metadata={"mime": mime},
    )


def turn(admin, on):
    return admin.put(URL, {"enabled": on}, content_type="application/json")


# The setting


def test_only_admins_see_or_change_it(user):
    client = Client()
    client.force_login(user)

    assert client.get(URL).status_code == 403
    assert (
        client.put(URL, {"enabled": False}, content_type="application/json")
    ).status_code == 403
    assert file_search.switched_on()


def test_new_install_starts_on(admin):
    assert admin.get(URL).json() == {
        "available": True,
        "enabled": True,
        "indexed": 0,
        "total": 0,
    }


def test_admin_turns_it_off_and_on(admin):
    assert turn(admin, False).json()["enabled"] is False
    assert not file_search.enabled()
    assert ServerSettings.objects.get().file_search is False

    assert turn(admin, True).json()["enabled"] is True
    assert file_search.enabled()


def test_unavailable_without_the_extractor(admin, settings):
    settings.EXTRACTOR_URL = ""

    state = admin.get(URL).json()

    assert state["available"] is False
    assert state["enabled"] is True
    assert not file_search.enabled()


def test_switch_keeps_the_public_address(admin):
    ServerSettings.objects.create(public_url="https://brain.example.com")

    turn(admin, False)

    assert ServerSettings.objects.get().public_url == "https://brain.example.com"


def test_rejects_a_missing_value(admin):
    assert admin.put(URL, {}, content_type="application/json").status_code == 400


def test_progress_counts_readable_uploads_done(admin, user):
    done = upload(user, "done.pdf")
    FileIndex.objects.create(item=done, source=done.file.name)
    given_up = upload(user, "broken.pdf")
    FileIndex.objects.create(item=given_up, source=given_up.file.name, attempts=4)
    upload(user, "waiting.pdf")
    replaced = upload(user, "new.pdf")
    FileIndex.objects.create(item=replaced, source="uploads/old.pdf")
    leased = upload(user, "busy.pdf")
    FileIndex.objects.create(
        item=leased, source=leased.file.name, retry_at=timezone.now()
    )
    upload(user, "archive.zip", mime="application/zip")

    state = admin.get(URL).json()

    assert (state["indexed"], state["total"]) == (2, 5)


# Off


def test_off_skips_dispatch_sweep_and_passages(
    api, user, settings, tmp_path, monkeypatch, django_capture_on_commit_callbacks
):
    settings.MEDIA_ROOT = tmp_path
    file_search.switch(False)
    indexed = upload(user)
    FileIndex.objects.create(item=indexed, source=indexed.file.name)
    ItemPassage.objects.create(item=indexed, position=0, text="cordillera")
    dispatch = Mock()
    monkeypatch.setattr(index_upload, "apply_async", dispatch)

    with django_capture_on_commit_callbacks(execute=True):
        response = api.post(
            "/api/items/capture/",
            {"file": SimpleUploadedFile("orchard.txt", b"plum blossom")},
            format="multipart",
        )
    sweep_uploads()

    assert response.status_code == 201
    dispatch.assert_not_called()
    assert index_upload() == 0
    assert FileIndex.objects.count() == 1
    assert api.get("/api/items/search/", {"q": "cordillera"}).json() == []
    assert ItemPassage.objects.filter(item=indexed).exists()

    file_search.switch(True)
    hits = api.get("/api/items/search/", {"q": "cordillera"}).json()
    assert hits[0]["item"]["id"] == str(indexed.pk)


def test_sweep_is_queued_only_while_on(db, monkeypatch):
    dispatch = Mock()
    monkeypatch.setattr(index_upload, "apply_async", dispatch)

    sweep_uploads()
    file_search.switch(False)
    sweep_uploads()

    dispatch.assert_called_once_with(expires=15)


def test_turning_it_off_stops_the_sweep_after_the_current_file(user, monkeypatch):
    for number in range(3):
        upload(user, f"{number}.pdf")

    def extract(path, mime, cursor):
        file_search.switch(False)
        yield from ()

    monkeypatch.setattr(content_index.extractors, "extract_batches", extract)

    assert index_upload() == 1
    assert FileIndex.objects.count() == 1


# Existing installs


def test_update_with_uploads_starts_off(user):
    migration = importlib.import_module(
        "apps.core.migrations.0003_serversettings_file_search"
    )
    upload(user)

    migration.off_where_files_wait(django_apps, None)

    assert ServerSettings.objects.get().file_search is False


def test_update_without_uploads_stays_on(user):
    migration = importlib.import_module(
        "apps.core.migrations.0003_serversettings_file_search"
    )
    Item.objects.create(kind=Item.Kind.NOTE, owner=user, body="no files")

    migration.off_where_files_wait(django_apps, None)

    assert not ServerSettings.objects.exists()
    assert file_search.switched_on()


# The indexer's gate


class FakeConnection:
    def __init__(self, row):
        self.row = row

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql):
        return Mock(fetchone=Mock(return_value=self.row))


@pytest.mark.parametrize(
    "row, current, expected",
    [(None, False, True), ((False,), True, False), ((True,), False, True)],
)
def test_gate_reads_the_switch(monkeypatch, row, current, expected):
    monkeypatch.setattr(psycopg, "connect", lambda **_: FakeConnection(row))

    assert indexer_gate.switched_on(current) is expected


@pytest.mark.parametrize("current", [True, False])
def test_gate_keeps_its_state_while_the_database_is_unreachable(monkeypatch, current):
    def refuse(**_):
        raise psycopg.OperationalError("refused")

    monkeypatch.setattr(psycopg, "connect", refuse)

    assert indexer_gate.switched_on(current) is current


def test_gate_starts_and_stops_the_worker(monkeypatch):
    states = iter([False, True, True, False])
    started = []

    class Worker:
        def __init__(self, command):
            assert command == indexer_gate.WORKER
            self.signals = []
            started.append(self)

        def poll(self):
            return None

        def send_signal(self, signum):
            self.signals.append(signum)

        def wait(self):
            return 0

    class Event:
        def __init__(self):
            self.ticks = 0

        def is_set(self):
            return self.ticks >= 4

        def set(self):
            self.ticks = 4

        def wait(self, seconds):
            assert seconds == indexer_gate.POLL_SECONDS
            self.ticks += 1

    monkeypatch.setattr(indexer_gate, "switched_on", lambda current: next(states))
    monkeypatch.setattr(indexer_gate.subprocess, "Popen", Worker)
    monkeypatch.setattr(indexer_gate.threading, "Event", Event)
    monkeypatch.setattr(indexer_gate.signal, "signal", Mock())

    assert indexer_gate.main() == 0

    assert len(started) == 1
    assert started[0].signals == [signal.SIGTERM]


def test_sweep_is_scheduled_whatever_the_settings_file(settings):
    entry = settings.CELERY_BEAT_SCHEDULE["sweep-uploads"]

    assert entry["task"] == sweep_uploads.name


def test_sweep_does_nothing_without_the_extractor(db, settings, monkeypatch):
    settings.EXTRACTOR_URL = ""
    dispatch = Mock()
    monkeypatch.setattr(index_upload, "apply_async", dispatch)

    sweep_uploads()

    dispatch.assert_not_called()
