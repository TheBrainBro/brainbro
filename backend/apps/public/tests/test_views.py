import pytest
from django.core.files.base import ContentFile
from rest_framework.test import APIClient

from apps.accounts.models import Profile
from apps.items.models import Item, NoteImage, NoteLink
from apps.public.handles import public_handle
from apps.public.publishing import publish, unpublish


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path


@pytest.fixture
def anyone():
    return APIClient()


def note(user, title="", body="text"):
    return Item.objects.create(owner=user, kind=Item.Kind.NOTE, title=title, body=body)


def stored_image(item, src):
    image = NoteImage.objects.create(
        owner=item.owner, note=item, source=NoteImage.Source.REMOTE, src=src
    )
    image.image.save("image.webp", ContentFile(b"img"))
    return image


# Publishing, as the owner


def test_publishing_gives_the_note_an_address(api, user):
    item = note(user, title="Trip plan")

    response = api.put(f"/api/items/{item.id}/publication/", {}, format="json")

    assert response.status_code == 200
    assert response.json()["public_slug"] == "trip-plan"
    assert response.json()["published_at"]


def page(api, item, **changes):
    return api.patch(f"/api/items/{item.id}/page/", changes, format="json")


def test_the_slug_can_be_changed(api, user):
    item = publish(note(user, title="Trip plan"))

    response = page(api, item, slug="japan-2026")

    assert response.status_code == 200
    assert response.json()["slug"] == "japan-2026"
    item.refresh_from_db()
    assert item.public_slug == "japan-2026"


def test_a_slug_in_use_is_refused(api, user):
    publish(note(user, title="Plan"))
    item = publish(note(user))

    response = page(api, item, slug="plan")

    assert response.status_code == 400
    assert response.json() == {"slug": "Another note already has this address."}


def test_someone_else_s_slug_is_free(api, user, other_user):
    publish(note(other_user, title="Plan"))
    item = publish(note(user))

    response = page(api, item, slug="plan")

    assert response.status_code == 200
    # They published first, so they got "author".
    assert response.json()["address"] == "/@author-2/"


def test_the_slug_can_have_periods(api, user):
    item = publish(note(user, title="Time"))

    response = page(api, item, slug="time.is")

    assert response.status_code == 200
    assert response.json()["slug"] == "time.is"


def test_a_slug_must_be_an_address(api, user):
    item = publish(note(user))

    response = page(api, item, slug="Trip plan")

    assert response.status_code == 400
    assert "slug" in response.json()


def test_page_settings_show_their_defaults(api, user):
    item = publish(note(user, body="# Trip\n\nTen days in **Japan**."))
    stored_image(item, "https://x/a.png")
    item.body += "\n\n![a](https://x/a.png)"
    item.save()

    data = api.get(f"/api/items/{item.id}/page/").json()

    assert data["title"] == ""
    assert data["defaults"] == {
        "title": "Trip",
        "description": "Ten days in Japan.",
        "image": "https://x/a.png",
    }
    assert data["preview"]["title"] == "Trip"
    assert data["preview"]["image_url"].startswith("/api/note-images/")


def test_page_settings_replace_the_defaults(api, user):
    item = publish(note(user, title="Trip", body="text"))
    stored_image(item, "https://x/a.png")

    data = page(api, item, title="Japan", description="Ten days", image="none").json()

    assert data["preview"] == {
        "title": "Japan",
        "description": "Ten days",
        "image_url": None,
    }

    data = page(api, item, title="").json()

    assert data["preview"]["title"] == "Trip"


def test_the_page_image_can_be_an_upload_not_in_the_text(api, user):
    item = publish(note(user, title="Trip", body="text"))
    upload = NoteImage.objects.create(
        owner=user, source=NoteImage.Source.PASTED, src="attachments/x.png"
    )
    upload.src = f"attachments/{upload.id}.png"
    upload.save()
    upload.image.save("image.webp", ContentFile(b"img"))

    data = page(api, item, image=upload.src).json()

    assert data["image"] == upload.src
    assert data["preview"]["image_url"].startswith("/api/note-images/")
    upload.refresh_from_db()
    assert upload.note == item
    assert upload.unused_since is None


def test_the_page_image_must_be_one_the_note_can_use(api, user):
    item = publish(note(user, title="Trip", body="text"))

    response = page(api, item, image="https://x/unknown.png")

    assert response.status_code == 400
    assert "image" in response.json()


def test_unpublishing_takes_it_down(api, anyone, user):
    item = publish(note(user, title="Plan"))

    response = api.delete(f"/api/items/{item.id}/publication/")

    assert response.status_code == 200
    assert response.json()["published_at"] is None
    assert anyone.get("/api/public/notes/author/plan/").status_code == 404


def test_only_notes_are_published(api, user):
    link = Item.objects.create(owner=user, kind=Item.Kind.LINK, url="https://x.com")

    response = api.put(f"/api/items/{link.id}/publication/", {}, format="json")

    assert response.status_code == 400


# Reading, as anyone


def test_anyone_reads_a_published_note(anyone, user):
    item = publish(note(user, title="Plan", body="# Plan\nSteps"))

    response = anyone.get("/api/public/notes/author/plan/")

    assert response.status_code == 200
    data = response.json()
    assert data["title"] == "Plan"
    assert data["body"] == "# Plan\nSteps"
    assert data["slug"] == "plan"
    # Nothing that says who owns it or where it is filed.
    assert set(data) == {
        "slug",
        "handle",
        "title",
        "body",
        "published_at",
        "edited_at",
        "author",
        "avatar_url",
        "images",
        "links",
        "notes",
    }
    assert str(item.id) not in response.content.decode()


def test_anyone_reads_a_note_at_a_slug_with_periods(anyone, user):
    publish(note(user, title="Chat", body="# Chat\nNotes"), "private-chat-v1.2.1")

    response = anyone.get("/api/public/notes/author/private-chat-v1.2.1/")

    assert response.status_code == 200
    assert response.json()["slug"] == "private-chat-v1.2.1"


def test_the_author_is_the_display_name_never_the_username(anyone, user):
    publish(note(user, title="Plan"))

    assert anyone.get("/api/public/notes/author/plan/").json()["author"] == ""

    Profile.objects.filter(user=user).update(display_name="Alex Rivera")
    response = anyone.get("/api/public/notes/author/plan/")

    assert response.json()["author"] == "Alex Rivera"
    assert user.username not in response.content.decode()


def test_notes_never_published_are_not_found(anyone, user):
    note(user, title="Plan")

    assert anyone.get("/api/public/notes/author/plan/").status_code == 404


def test_the_index_lists_published_notes_last_first(anyone, user, other_user):
    first = publish(note(user, title="First"))
    publish(note(other_user, body="# Second\nmore"))
    unpublish(publish(note(user, title="Taken down")))
    note(user, title="Private")

    response = anyone.get("/api/public/notes/")

    assert response.status_code == 200
    results = response.json()["results"]
    assert [entry["title"] for entry in results] == ["Second", "First"]
    assert results[1] == {
        "slug": "first",
        "title": "First",
        "published_at": first.published_at.isoformat().replace("+00:00", "Z"),
        "url": "/@author/first",
        "excerpt": "text",
        "image_url": None,
    }
    assert results[0]["url"] == "/@author-2/second"


def test_links_lead_only_to_published_notes(anyone, user, other_user):
    publish(note(user, title="Public"))
    note(user, title="Private")
    publish(note(other_user, title="Theirs"))
    page = publish(note(user, title="Page", body="[[Public]] [[Private]] [[Theirs]]"))

    data = anyone.get(f"/api/public/notes/author/{page.public_slug}/").json()

    assert {"url": "/@author/public", "title": "Public"} in data["notes"]
    titles = [entry["title"] for entry in data["notes"]]
    assert "Private" not in titles
    assert "Theirs" not in titles


def test_a_title_that_finds_a_private_note_leads_nowhere(anyone, user):
    # Both are "Plan": links find the private one, made first.
    note(user, title="Plan")
    publish(note(user, title="Plan"))
    page = publish(note(user, title="Page", body="[[Plan]]"))

    data = anyone.get(f"/api/public/notes/author/{page.public_slug}/").json()

    assert "Plan" not in [entry["title"] for entry in data["notes"]]


# Images


def test_a_published_note_s_images_are_public(anyone, user):
    item = publish(note(user, title="Plan", body="![a](https://x/a.png)"))
    image = stored_image(item, "https://x/a.png")

    data = anyone.get("/api/public/notes/author/plan/").json()
    url = data["images"]["https://x/a.png"]["url"]

    assert url.startswith(f"/api/public/notes/author/plan/images/{image.id}/")
    response = anyone.get(url)
    assert response.status_code == 200
    assert response["Cache-Control"] == "public, max-age=300"
    assert b"".join(response.streaming_content) == b"img"


def test_card_images_are_public_too(anyone, user):
    item = publish(note(user, title="Plan"))
    link = NoteLink.objects.create(owner=user, note=item, url="https://x/")
    link.image.save("image.webp", ContentFile(b"img"))

    data = anyone.get("/api/public/notes/author/plan/").json()
    url = data["links"]["https://x/"]["image_url"]

    assert url.startswith(f"/api/public/notes/author/plan/links/{link.id}/image/")
    assert anyone.get(url).status_code == 200


def test_images_stop_being_public_when_the_note_is_taken_down(anyone, user):
    item = publish(note(user, title="Plan"))
    image = stored_image(item, "https://x/a.png")
    unpublish(item)

    response = anyone.get(f"/api/public/notes/author/plan/images/{image.id}/")

    assert response.status_code == 404


def test_other_notes_images_are_not_served_through_a_public_one(anyone, user):
    publish(note(user, title="Plan"))
    private = stored_image(note(user, title="Private"), "https://x/a.png")

    response = anyone.get(f"/api/public/notes/author/plan/images/{private.id}/")

    assert response.status_code == 404


def pasted_file(item, name="a.pdf", data=b"%PDF-1.4 x"):
    attachment = NoteImage.objects.create(
        owner=item.owner,
        note=item,
        source="pasted",
        kind="file",
        status="ready",
        src=f"attachments/{name}",
        metadata={"filename": name, "mime": "application/pdf", "size": len(data)},
    )
    attachment.original.save("original.pdf", ContentFile(data))
    return attachment


def test_a_published_note_s_files_are_public(anyone, user):
    item = publish(note(user, title="Plan"))
    attachment = pasted_file(item)

    data = anyone.get("/api/public/notes/author/plan/").json()
    entry = data["images"][attachment.src]
    url = entry.pop("file_url")

    assert entry == {
        "status": "ready",
        "url": None,
        "kind": "file",
        "filename": "a.pdf",
        "mime": "application/pdf",
        "size": 10,
    }
    assert url.startswith(f"/api/public/notes/author/plan/files/{attachment.id}/")
    response = anyone.get(url)
    assert response.status_code == 200
    assert response["Content-Disposition"].startswith("attachment;")
    assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
    assert response["Cache-Control"] == "public, max-age=300"
    assert b"".join(response.streaming_content) == b"%PDF-1.4 x"


def test_a_published_pdf_s_first_page_is_public(anyone, user):
    item = publish(note(user, title="Plan"))
    attachment = pasted_file(item)
    attachment.image.save("image.webp", ContentFile(b"page"))

    entry = anyone.get("/api/public/notes/author/plan/").json()["images"]
    url = entry[attachment.src]["url"]

    assert url.startswith(f"/api/public/notes/author/plan/images/{attachment.id}/")
    response = anyone.get(url)
    assert response.status_code == 200
    assert response["Content-Type"] == "image/webp"
    assert b"".join(response.streaming_content) == b"page"


def test_files_stop_being_public_when_the_note_is_taken_down(anyone, user):
    item = publish(note(user, title="Plan"))
    attachment = pasted_file(item)
    unpublish(item)

    response = anyone.get(f"/api/public/notes/author/plan/files/{attachment.id}/")

    assert response.status_code == 404


def test_other_notes_files_are_not_served_through_a_public_one(anyone, user):
    publish(note(user, title="Plan"))
    private = pasted_file(note(user, title="Private"))

    response = anyone.get(f"/api/public/notes/author/plan/files/{private.id}/")

    assert response.status_code == 404


# An author's page


def test_an_author_s_page_says_who_they_are(anyone, user):
    publish(note(user, title="Plan"))
    Profile.objects.filter(user=user).update(display_name="Alex Rivera")

    response = anyone.get("/api/public/authors/author/")

    assert response.json() == {
        "handle": "author",
        "author": "Alex Rivera",
        "avatar_url": None,
    }
    assert user.username not in response.content.decode()


def test_no_such_author_is_not_found(anyone, db):
    assert anyone.get("/api/public/authors/nobody/").status_code == 404


def test_an_author_s_notes_are_listed_on_their_own(anyone, user, other_user):
    publish(note(user, title="Mine"))
    publish(note(other_user, title="Theirs"))
    note(user, title="Private")

    results = anyone.get("/api/public/notes/?author=author").json()["results"]

    assert [(entry["title"], entry["url"]) for entry in results] == [
        ("Mine", "/@author/mine")
    ]


def test_the_list_shows_the_start_of_each_note_and_its_cover(anyone, user):
    body = "# Plan\n\nTen days.\n\n![a](https://x/a.png)"
    item = publish(note(user, title="Plan", body=body))
    image = stored_image(item, "https://x/a.png")

    entry = anyone.get("/api/public/notes/").json()["results"][0]

    assert entry["excerpt"] == "Ten days."
    path = f"/api/public/notes/author/plan/images/{image.id}/"
    assert entry["image_url"].startswith(path)


def avatar(user):
    profile = Profile.objects.get(user=user)
    profile.avatar.save("me.webp", ContentFile(b"img"))
    return profile


def test_an_author_s_photo_shows_while_they_publish(anyone, user):
    item = publish(note(user, title="Plan"))
    avatar(user)

    url = anyone.get("/api/public/authors/author/").json()["avatar_url"]

    assert url.startswith("/api/public/authors/author/avatar/")
    assert anyone.get("/api/public/notes/author/plan/").json()["avatar_url"] == url
    response = anyone.get(url)
    assert response.status_code == 200
    assert b"".join(response.streaming_content) == b"img"

    unpublish(item)
    assert anyone.get(url).status_code == 404


def test_a_note_can_be_published_unlisted(api, user):
    item = note(user, title="Trip")

    response = api.put(
        f"/api/items/{item.id}/publication/", {"listed": False}, format="json"
    )

    assert response.status_code == 200
    assert response.json()["public_listed"] is False
    assert response.json()["public_url"] == f"/@{public_handle(user.id)}/trip"


def test_notes_are_listed_unless_told_otherwise(api, user):
    item = note(user, title="Trip")

    response = api.put(f"/api/items/{item.id}/publication/", {}, format="json")

    assert response.json()["public_listed"] is True


def test_an_unlisted_note_opens_but_lists_nowhere(anyone, user):
    publish(note(user, title="Hidden"), listed=False)
    publish(note(user, title="Shown"))
    handle = public_handle(user.id)

    assert anyone.get(f"/api/public/notes/{handle}/hidden/").status_code == 200
    everyone = anyone.get("/api/public/notes/").json()["results"]
    theirs = anyone.get(f"/api/public/notes/?author={handle}").json()["results"]
    assert [entry["title"] for entry in everyone] == ["Shown"]
    assert [entry["title"] for entry in theirs] == ["Shown"]


def test_links_to_an_unlisted_note_keep_working(anyone, user):
    publish(note(user, title="Hidden"), listed=False)
    publish(note(user, title="Shown", body="See [[Hidden]]"))
    handle = public_handle(user.id)

    data = anyone.get(f"/api/public/notes/{handle}/shown/").json()

    assert {"url": f"/@{handle}/hidden", "title": "Hidden"} in data["notes"]


def published_before_1_5(user, title, body="text"):
    """A note published when suggested slugs kept underscores (`my_note-title`)."""
    item = publish(note(user, title=title, body=body))
    Item.objects.filter(pk=item.pk).update(public_slug="my_note-title")
    item.refresh_from_db()
    return item


def test_a_note_published_with_an_underscore_still_opens(anyone, user):
    published_before_1_5(user, "my_note title")

    response = anyone.get("/api/public/notes/author/my_note-title/")

    assert response.status_code == 200
    assert response.json()["slug"] == "my_note-title"


def test_a_list_with_an_underscore_note_and_its_cover_still_loads(anyone, user):
    body = "# Plan\n\nTen days.\n\n![a](https://x/a.png)"
    item = published_before_1_5(user, "my_note title", body)
    image = stored_image(item, "https://x/a.png")

    response = anyone.get("/api/public/notes/")

    assert response.status_code == 200
    path = f"/api/public/notes/author/my_note-title/images/{image.id}/"
    assert response.json()["results"][0]["image_url"].startswith(path)
