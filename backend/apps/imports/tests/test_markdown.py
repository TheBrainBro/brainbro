import io
import zipfile

import pytest
from PIL import Image

from apps.boards.models import Board
from apps.imports.brainbro import Source, import_zip
from apps.imports.markdown import html_to_markdown
from apps.items.models import Item, NoteImage


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buffer, "PNG")
    return buffer.getvalue()


def folder(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    buffer.seek(0)
    return buffer


def import_folder(user, files):
    source, counts = import_zip(user, folder(files), Source.MARKDOWN)
    assert source == Source.MARKDOWN
    return counts


def test_markdown_and_text_files_become_notes_in_their_folders(user):
    counts = import_folder(
        user,
        {
            "Notes/Ideas.md": "# Ideas\n\nmany",
            "Notes/Old.markdown": "older",
            "Todo.txt": "milk",
            "Notes/board.canvas": "{}",
        },
    )

    assert counts["notes"] == 3 and counts["collections"] == 1
    ideas = Item.objects.get(title="Ideas")
    assert (ideas.body, ideas.status) == ("# Ideas\n\nmany", "organized")
    assert ideas.collections.get().name == "Notes"
    assert Item.objects.get(title="Old").body == "older"
    todo = Item.objects.get(title="Todo")
    assert (todo.body, todo.status) == ("milk", "inbox")
    # No canvases here: it is a file like any other.
    assert not Board.objects.exists()
    assert counts["files"] == 1


def test_links_to_other_files_become_links_by_title(user):
    import_folder(
        user,
        {
            "Home.md": (
                "See [the plan](Work/Plan.md#steps), [Page](<Work/My page.html>), "
                "[Plan](Work/Plan.md), [site](https://example.com/a.md) "
                "and [gone](Missing.md)."
            ),
            "Work/Plan.md": "steps",
            "Work/My page.html": "<title>A page</title><p>hi</p>",
        },
    )

    assert Item.objects.get(title="Home").body == (
        "See [[Plan|the plan]], [[A page|Page]], [[Plan]], "
        "[site](https://example.com/a.md) and [gone](Missing.md)."
    )


def test_html_pages_become_notes(user):
    counts = import_folder(
        user,
        {
            "Pages/Trip.html": (
                "<html><head><title>Our  trip</title><style>p{}</style></head>"
                "<body><h1>Trip</h1><script>alert(1)</script>"
                '<p>We went <a href="Beach.htm">to the beach</a> and '
                '<a href="https://example.com">here</a>.</p>'
                '<img src="img/sun.png" alt="Sun">'
                '<img src="data:image/png;base64,AAAA">'
                "<ul><li>one</li><li>two</li></ul></body></html>"
            ),
            "Pages/Beach.htm": "<body><h1>The beach</h1><p>sand</p></body>",
            "Pages/img/sun.png": png(),
            "Pages/Index.html": '<a href="Our%20trip/../Trip.html">trip</a>',
        },
    )

    assert counts["notes"] == 3 and counts["images"] == 0
    trip = Item.objects.get(title="Our trip")
    sun = NoteImage.objects.get(note=trip)
    assert trip.body == (
        "# Trip\n\n"
        "We went [[The beach|to the beach]] and [here](https://example.com).\n\n"
        f"![Sun]({sun.src})\n\n"
        "- one\n- two\n"
    )
    assert Item.objects.get(title="Index").body == "[[Our trip|trip]]\n"
    # Zipped as its folder: what is in it is at the top.
    assert Item.objects.get(title="The beach").status == "inbox"


def test_paths_with_spaces_stay_whole():
    assert html_to_markdown(
        b'<img src="my pics/a b.png" alt="x"> <a href="Other page.html">o</a>'
    ) == (None, "![x](my%20pics/a%20b.png) [o](Other%20page.html)\n")


def test_html_without_a_title_is_named_after_its_file():
    assert html_to_markdown(b"<p>just text</p>") == (None, "just text\n")
    assert html_to_markdown(b"") == (None, "")


def test_large_files_are_skipped(user, monkeypatch):
    monkeypatch.setattr("apps.imports.markdown.MAX_NOTE_SIZE", 10)
    monkeypatch.setattr("apps.imports.markdown.MAX_HTML_SIZE", 40)

    counts = import_folder(
        user,
        {
            "big.md": "x" * 11,
            "big.html": "<p>" + "x" * 40 + "</p>",
            # Small enough as HTML, too long once turned into text.
            "wordy.html": "<p>" + "x" * 20 + "</p>",
            "small.md": "ok",
        },
    )

    assert counts["skipped"] == 3
    assert list(Item.objects.values_list("title", flat=True)) == ["small"]


def test_the_same_zip_without_saying_so_is_a_vault(user):
    source, counts = import_zip(user, folder({"Page.html": "<p>hi</p>"}))

    assert source == Source.OBSIDIAN
    assert counts["notes"] == 0 and counts["files"] == 1
