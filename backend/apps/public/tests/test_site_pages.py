import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import Profile
from apps.items.models import Collection, Item
from apps.public.models import Redirect, Site
from apps.public.publishing import publish

BLOG = "blog.example.com"
INDEX = (
    "<html><head>"
    '<link rel="stylesheet" crossorigin href="/static/assets/index-abc.css">'
    "</head><body></body></html>"
)


@pytest.fixture(autouse=True)
def build(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    (tmp_path / "index.html").write_text(INDEX)
    settings.FRONTEND_DIST_DIR = tmp_path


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


def note(user, title, body="Some text.", collection=None):
    item = Item.objects.create(owner=user, kind=Item.Kind.NOTE, title=title, body=body)
    if collection:
        collection.items.add(item)
    return item


def get(client, path, **headers):
    return client.get(path, HTTP_HOST=BLOG, **headers)


def test_a_note_with_a_post_from_x_sizes_it(client, user, blog, writing):
    publish(
        note(user, "Hello", '[Post](https://x.com/jack/status/20 "embed")', writing)
    )

    html = get(client, "/hello").content.decode()

    assert 'src="http://embed.testserver/x/20"' in html
    assert 'src="/static/public/embeds.js"' in html


def test_a_note_without_one_loads_no_embed_script(client, user, blog, writing):
    publish(note(user, "Hello", "A **bold** claim.", writing))

    assert "embeds.js" not in get(client, "/hello").content.decode()


def test_a_post_is_in_the_html(client, user, blog, writing):
    publish(note(user, "Hello", "A **bold** claim.", writing))

    html = get(client, "/hello").content.decode()

    assert "<strong>bold</strong> claim" in html
    assert "<h1" in html and ">Hello</h1>" in html
    assert "<script src" not in html
    assert 'id="root"' not in html


def test_the_index_lists_posts_as_plain_links(client, user, blog, writing):
    publish(note(user, "Hello", "Start of the text.", writing))

    html = get(client, "/").content.decode()

    assert 'href="/hello"' in html
    assert "Start of the text." in html


def test_an_unknown_address_is_a_real_404(client, blog):
    response = get(client, "/nope")

    assert response.status_code == 404
    assert "This page doesn&#x27;t exist" in response.content.decode()
    assert 'content="noindex"' in response.content.decode()


def test_an_address_with_no_route_is_the_blog_s_404_too(client, blog):
    response = get(client, "/Some/Old/Page.html")

    assert response.status_code == 404
    assert "This page doesn" in response.content.decode()


def test_an_unknown_category_is_a_404(client, blog):
    assert get(client, "/c/nope").status_code == 404


def test_a_private_note_is_a_404(client, user, blog, writing):
    note(user, "Secret", collection=writing)

    assert get(client, "/secret").status_code == 404


def test_a_note_taken_down_is_a_404(client, user, blog, writing):
    item = publish(note(user, "Hello", collection=writing))
    Item.objects.filter(id=item.id).update(published_at=None)

    assert get(client, "/hello").status_code == 404


def test_an_unlisted_note_opens_but_is_not_listed(client, user, blog, writing):
    publish(note(user, "Hidden", collection=writing), listed=False)

    assert get(client, "/hidden").status_code == 200
    assert 'href="/hidden"' not in get(client, "/").content.decode()


def test_categories_are_tabs(client, user, blog, writing):
    travel = Collection.objects.create(owner=user, name="Travel", parent=writing)
    publish(note(user, "Tokyo", collection=travel))
    publish(note(user, "Other", collection=writing))

    html = get(client, "/c/travel").content.decode()

    assert re.search(r'href="/c/travel"\s+aria-current="page"', html)
    assert 'href="/tokyo"' in html
    assert 'href="/other"' not in html


def test_a_post_offers_the_blog_s_other_posts(client, user, blog, writing):
    publish(note(user, "One", collection=writing))
    publish(note(user, "Two", collection=writing))

    html = get(client, "/one").content.decode()

    assert 'href="/two"' in html
    assert 'href="/one"' not in html


def test_a_post_links_its_published_notes_only(client, user, blog, writing):
    publish(note(user, "Packing", collection=writing))
    note(user, "Secret", collection=writing)
    publish(note(user, "Plan", "[[Packing]] and [[Secret]]", writing))

    html = get(client, "/plan").content.decode()

    assert '<a class="wikilink" href="/packing">Packing</a>' in html
    assert 'href="/secret"' not in html


def test_a_post_describes_itself_to_search_engines(client, user, blog, writing):
    Profile.objects.update_or_create(user=user, defaults={"display_name": "Alex"})
    item = publish(note(user, "Hello", "A claim </script> here.", writing))
    item.edited_at = timezone.now()
    item.save(update_fields=["edited_at"])

    html = get(client, "/hello").content.decode()

    block = re.search(r'ld\+json">(.*?)</script>', html, re.DOTALL)[1]
    data = json.loads(block)
    assert data["@type"] == "BlogPosting"
    assert data["headline"] == "Hello"
    assert data["url"] == f"https://{BLOG}/hello"
    assert data["author"] == {"@type": "Person", "name": "Alex"}
    assert data["dateModified"]
    assert "</script> here" not in block
    assert 'property="article:published_time"' in html


def published_on(item, published, edited=None):
    item.published_at = published
    item.edited_at = edited
    item.save(update_fields=["published_at", "edited_at"])


def structured_data(html):
    return json.loads(re.search(r'ld\+json">(.*?)</script>', html, re.DOTALL)[1])


def test_a_same_day_edit_shows_only_the_published_date(client, user, blog, writing):
    item = publish(note(user, "Hello", collection=writing))
    moment = datetime(2026, 12, 29, 9, tzinfo=ZoneInfo("UTC"))
    published_on(item, moment, moment + timedelta(hours=5))

    html = get(client, "/hello").content.decode()

    assert "December 29, 2026" in html
    assert "Updated" not in html
    assert structured_data(html)["dateModified"]
    assert 'property="article:modified_time"' in html


def test_a_later_day_edit_shows_both_dates(client, user, blog, writing):
    item = publish(note(user, "Hello", collection=writing))
    moment = datetime(2026, 12, 29, 9, tzinfo=ZoneInfo("UTC"))
    published_on(item, moment, moment + timedelta(days=2))

    html = get(client, "/hello").content.decode()

    assert "December 29, 2026" in html
    assert "Updated <time" in html and "December 31, 2026</time>" in html


def test_the_day_is_the_one_the_page_shows(client, settings, user, blog, writing):
    settings.TIME_ZONE = "America/New_York"
    item = publish(note(user, "Hello", collection=writing))
    # 6 pm and 9 pm in New York: 11 pm and 2 am, on two different days, in UTC.
    published = datetime(2026, 12, 29, 18, tzinfo=ZoneInfo("America/New_York"))
    published_on(item, published, published + timedelta(hours=3))

    html = get(client, "/hello").content.decode()

    assert "December 29, 2026" in html
    assert "Updated" not in html


def test_page_settings_are_not_an_edit(client, user, blog, writing):
    item = publish(note(user, "Hello", collection=writing))
    published_on(item, timezone.now() - timedelta(days=3))
    item.public_title = "A better title"
    item.public_description = "What it is about."
    item.save(update_fields=["public_title", "public_description", "updated_at"])

    html = get(client, "/hello").content.decode()

    assert "Updated" not in html
    assert "dateModified" not in html


def test_the_page_follows_the_visitor_s_language(client, user, blog, writing):
    publish(note(user, "Hello", collection=writing))

    english = get(client, "/hello")
    spanish = get(client, "/hello", HTTP_ACCEPT_LANGUAGE="es-ES,es;q=0.9,en;q=0.8")

    assert "All posts" in english.content.decode()
    assert '<html lang="en">' in english.content.decode()
    assert "Todas las publicaciones" in spanish.content.decode()
    assert '<html lang="es">' in spanish.content.decode()
    assert re.search(r"\d+ de [a-z]+ de \d{4}", spanish.content.decode())
    assert "Accept-Language" in spanish["Vary"]


def test_a_language_it_doesn_t_speak_falls_back_to_english(client, blog):
    html = get(client, "/", HTTP_ACCEPT_LANGUAGE="fr-FR").content.decode()

    assert '<html lang="en">' in html


def test_the_stylesheet_is_the_app_s(client, blog):
    html = get(client, "/").content.decode()

    assert '<link rel="stylesheet" href="/static/assets/index-abc.css" />' in html


def test_the_powered_by_line_can_be_turned_off(client, blog):
    assert "brainbro.app" in get(client, "/").content.decode()

    Site.objects.filter(id=blog.id).update(powered_by=False)

    assert "brainbro.app" not in get(client, "/").content.decode()


def test_what_a_blog_writes_about_itself_is_escaped(client, blog):
    Site.objects.filter(id=blog.id).update(description="<img src=x onerror=y>")

    assert "<img src=x" not in get(client, "/").content.decode()


def test_old_addresses_still_redirect(client, user, blog):
    Redirect.objects.create(owner=user, site=blog, path="/old", target="/new")

    response = get(client, "/old")

    assert response.status_code == 301
    assert response["Location"] == "/new"


def test_a_post_at_a_slug_with_periods_is_at_the_root(client, user, blog, writing):
    publish(note(user, "Time", "What time it is.", writing), "time.is")

    response = get(client, "/time.is")

    assert response.status_code == 200
    html = response.content.decode()
    assert "What time it is." in html
    assert f'<link rel="canonical" href="https://{BLOG}/time.is"' in html


def test_an_old_address_can_lead_to_a_slug_with_periods(client, user, blog, writing):
    publish(note(user, "Chat", "Notes.", writing), "private-chat-v1.2.1")
    Redirect.objects.create(
        owner=user, site=blog, path="/v1.2.1", target="/private-chat-v1.2.1"
    )

    response = get(client, "/v1.2.1")

    assert response.status_code == 301
    assert get(client, response["Location"]).status_code == 200


def test_a_head_request_answers(client, blog):
    assert client.head("/", HTTP_HOST=BLOG).status_code == 200


def test_a_post_published_with_an_underscore_is_at_the_root(
    client, user, blog, writing
):
    item = publish(note(user, "Time", "What time it is.", writing))
    Item.objects.filter(pk=item.pk).update(public_slug="my_note-title")

    response = get(client, "/my_note-title")

    assert response.status_code == 200
    assert "What time it is." in response.content.decode()
