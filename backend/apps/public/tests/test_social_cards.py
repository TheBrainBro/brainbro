import io
import re

import pytest
from django.core.files.base import ContentFile
from PIL import Image
from redis.exceptions import RedisError

from apps.accounts.models import Profile
from apps.items.models import Collection, Item
from apps.public import social_cards
from apps.public.models import Site
from apps.public.publishing import publish, unpublish
from apps.public.social_cards import (
    fit_title,
    font,
    label_text,
    render_card,
    shorten,
    title_text,
    wrap,
)

BLOG = "blog.example.com"
INDEX = "<html><head><title>BrainBro</title></head><body></body></html>"


@pytest.fixture(autouse=True)
def build(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    (tmp_path / "index.html").write_text(INDEX)
    settings.FRONTEND_DIST_DIR = tmp_path
    settings.EMBED_URL = ""


@pytest.fixture
def writing(user):
    return Collection.objects.create(owner=user, name="Writing")


@pytest.fixture
def blog(user, writing):
    return Site.objects.create(
        owner=user,
        hostname=BLOG,
        collection=writing,
        title="Alex writes",
        status=Site.Status.VERIFIED,
    )


def post(user, title, collection=None):
    item = Item.objects.create(owner=user, kind=Item.Kind.NOTE, title=title, body="x")
    if collection:
        item.collections.add(collection)
    return publish(item)


def card_url(client, path, host=BLOG):
    html = client.get(path, HTTP_HOST=host).content.decode()
    found = re.search(r'<meta property="og:image" content="([^"]*)" />', html)
    return found[1] if found else None


def picture(color="red"):
    output = io.BytesIO()
    Image.new("RGB", (200, 200), color).save(output, format="WEBP")
    return ContentFile(output.getvalue())


def as_image(data):
    return Image.open(io.BytesIO(data))


@pytest.fixture
def no_raqm(monkeypatch):
    monkeypatch.setattr(social_cards, "lays_out_right_to_left", lambda: False)


@pytest.fixture
def renders(monkeypatch):
    """The titles of the cards drawn, one per time one is."""
    drawn = []
    real = social_cards.render_card

    def counted(title, *args, **kwargs):
        drawn.append(title)
        return real(title, *args, **kwargs)

    monkeypatch.setattr(social_cards, "render_card", counted)
    return drawn


class Measured:
    """A font that counts how many times it measures text."""

    def __init__(self, face):
        self.face = face
        self.measures = 0

    def getlength(self, text):
        self.measures += 1
        return self.face.getlength(text)


# Drawing


@pytest.mark.parametrize(
    "title",
    [
        "Hello",
        "Ten days in Japan: what to pack, where to stay and what to skip " * 4,
        "Árbol, niño y pingüino",
        "Привет, мир",
        "Tiếng Việt",
        "Launch day 🚀🎉",
        "Supercalifragilisticexpialidocious" * 5,
    ],
)
def test_a_card_is_a_1200_by_630_jpeg(title):
    image = as_image(render_card(title, "Alex writes", initial="A"))

    assert image.format == "JPEG"
    assert image.size == (1200, 630)


def test_a_card_without_a_label_or_initial_still_draws():
    assert render_card("Hello", "", initial="") is not None


def test_what_no_font_draws_is_left_out():
    assert title_text("Launch 🚀 day")[1] == "Launch day"


def test_the_title_keeps_one_font_when_it_can():
    assert title_text("Launch 🚀")[0] == "Fredoka.ttf"
    assert title_text("Привет")[0] == "Nunito.ttf"


def test_a_title_with_nothing_to_draw_has_no_card():
    assert title_text("🚀🎉")[1] == ""
    assert render_card("🚀🎉", "Alex", initial="A") is None
    assert render_card("日本語", "Alex", initial="A") is None


def test_a_long_title_is_cut_on_a_word_with_an_ellipsis():
    _, lines = fit_title("Fredoka.ttf", "word " * 200, 1040)

    assert len(lines) == 4
    assert lines[-1].endswith("word…")


def test_a_long_word_is_cut_with_few_measures():
    face = Measured(font("Fredoka.ttf", 76, "SemiBold"))

    lines = wrap("x" * 500, face, 1040)

    assert "".join(lines) == "x" * 500
    assert all(face.face.getlength(line) <= 1040 for line in lines)
    assert face.measures < 300


def test_a_long_line_is_shortened_with_few_measures():
    face = Measured(font("Nunito.ttf", 34, "Bold"))

    line = shorten("x" * 2000, face, 500)

    assert line.endswith("…")
    assert face.face.getlength(line) <= 500
    assert face.measures < 30


def test_a_card_with_a_very_long_word_still_draws():
    assert render_card("x" * 500, "Alex", initial="A") is not None


@pytest.mark.parametrize("title", ["שלום עולם", "مرحبا بالعالم", "Hello שלום"])
def test_a_right_to_left_title_has_no_card_without_raqm(no_raqm, title):
    assert title_text(title)[1] == ""
    assert render_card(title, "Alex", initial="A") is None


def test_a_right_to_left_name_is_left_off_the_card_without_raqm(no_raqm):
    assert label_text("הבלוג שלי") == ""
    assert label_text("Alex") == "Alex"
    assert render_card("Trip plan", "הבלוג שלי", initial="A") is not None


def test_a_right_to_left_title_draws_when_pillow_can_lay_it_out(monkeypatch):
    monkeypatch.setattr(social_cards, "lays_out_right_to_left", lambda: True)

    assert title_text("שלום עולם")[1] == "שלום עולם"


# Pages


def test_a_post_with_no_image_shares_its_card(client, user, blog, writing):
    post(user, "Hello", writing)

    url = card_url(client, "/hello")

    assert url.startswith(f"http://{BLOG}/api/public/notes/author/hello/card/?v=")


def test_the_card_address_changes_with_what_it_shows(client, user, blog, writing):
    item = post(user, "Hello", writing)
    first = card_url(client, "/hello")
    assert card_url(client, "/hello") == first

    item.public_title = "Hello again"
    item.save(update_fields=["public_title"])
    renamed = card_url(client, "/hello")
    assert renamed != first

    blog.title = "Alex's notes"
    blog.save(update_fields=["title"])
    assert card_url(client, "/hello") != renamed


def test_the_card_address_changes_with_the_blogs_photo(client, user, blog, writing):
    post(user, "Hello", writing)
    before = card_url(client, "/hello")

    blog.avatar.save("a.webp", picture())

    assert card_url(client, "/hello") != before


def test_a_public_note_off_a_blog_shares_its_card(client, user):
    Profile.objects.update_or_create(user=user, defaults={"display_name": "Alex"})
    post(user, "Hello")

    url = card_url(client, "/@alex/hello", host="testserver")

    assert url.startswith("http://testserver/api/public/notes/alex/hello/card/?v=")


def test_a_post_whose_title_the_card_cant_draw_shares_no_image(
    client, user, blog, writing
):
    item = post(user, "🚀", writing)

    assert card_url(client, f"/{item.public_slug}") is None


def test_a_right_to_left_post_shares_no_card_without_raqm(
    client, user, blog, writing, no_raqm
):
    item = post(user, "שלום עולם", writing)

    assert card_url(client, f"/{item.public_slug}") is None


# The card itself


def test_anyone_reads_a_published_notes_card(client, user, blog, writing):
    post(user, "Hello", writing)

    response = client.get(card_url(client, "/hello"), HTTP_HOST=BLOG)

    assert response.status_code == 200
    assert response["Content-Type"] == "image/jpeg"
    assert response["Cache-Control"].startswith("public, max-age=")
    assert as_image(response.content).size == (1200, 630)


def test_a_card_shows_the_blogs_photo(client, user, blog, writing):
    post(user, "Hello", writing)
    blog.avatar.save("a.webp", picture("red"))

    response = client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    red, green, blue = as_image(response.content).getpixel((116, 514))
    assert red > 200 and green < 60 and blue < 60


def test_an_unusable_photo_falls_back_to_the_letter(client, user, blog, writing):
    post(user, "Hello", writing)
    blog.avatar.save("a.webp", ContentFile(b"not an image"))

    response = client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    assert response.status_code == 200


def test_an_unpublished_note_has_no_card(client, user, blog, writing):
    item = post(user, "Hello", writing)
    unpublish(item)

    response = client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    assert response.status_code == 404


def test_a_title_with_nothing_to_draw_has_no_card_to_read(client, user, blog, writing):
    item = post(user, "🚀", writing)

    response = client.get(
        f"/api/public/notes/author/{item.public_slug}/card/", HTTP_HOST=BLOG
    )

    assert response.status_code == 404


def test_a_card_is_drawn_once_per_version(client, user, blog, writing, renders):
    post(user, "Hello", writing)
    url = card_url(client, "/hello")

    first = client.get(url, HTTP_HOST=BLOG)
    again = client.get(url, HTTP_HOST=BLOG)
    other = client.get(
        "/api/public/notes/author/hello/card/?v=anything", HTTP_HOST=BLOG
    )

    assert renders == ["Hello"]
    assert first.content == again.content == other.content
    assert other.status_code == 200


def test_a_card_is_drawn_again_when_what_it_shows_changes(
    client, user, blog, writing, renders
):
    item = post(user, "Hello", writing)
    client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    item.public_title = "Hello again"
    item.save(update_fields=["public_title"])
    client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    assert renders == ["Hello", "Hello again"]


def test_a_card_still_draws_while_the_cache_is_down(
    client, user, blog, writing, renders, monkeypatch
):
    def down(*args, **kwargs):
        raise RedisError("down")

    monkeypatch.setattr(social_cards.cache, "get", down)
    monkeypatch.setattr(social_cards.cache, "set", down)
    post(user, "Hello", writing)

    response = client.get("/api/public/notes/author/hello/card/", HTTP_HOST=BLOG)

    assert response.status_code == 200
    assert renders == ["Hello"]
