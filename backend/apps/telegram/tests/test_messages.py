from pathlib import Path

import pytest

from apps.items.models import Item, NoteImage
from apps.public.note_html import markdown
from apps.telegram import bot
from apps.telegram.messages import Unsupported, save_message

from .conftest import png, webp

VOICE = (Path(__file__).parents[2] / "items/tests/files/voice.ogg").read_bytes()


def test_text_becomes_a_note_and_a_lone_url_a_link(user, fake_bot):
    note = save_message(user, {"text": "Buy milk\nand eggs"})
    link = save_message(user, {"text": "https://example.com/a"})

    assert (note.kind, note.status, note.body) == (
        "note",
        "inbox",
        "Buy milk\nand eggs",
    )
    assert (link.kind, link.url, link.preview_status) == (
        "link",
        "https://example.com/a",
        "pending",
    )


def test_hidden_links_become_markdown_counting_utf16(user, fake_bot):
    # The emoji takes two UTF-16 code units, which entity offsets count.
    text = "🙂 Read this article (now)"
    entities = [
        {"type": "bold", "offset": 0, "length": 2},
        {"type": "text_link", "offset": 8, "length": 4, "url": "https://example.com/x"},
        {
            "type": "text_link",
            "offset": 13,
            "length": 7,
            "url": "https://example.com/a b",
        },
    ]

    note = save_message(user, {"text": text, "entities": entities})

    assert note.body == (
        "🙂 Read [this](https://example.com/x) "
        "[article](<https://example.com/a b>) (now)"
    )


def test_the_largest_photo_with_its_caption(user, fake_bot):
    fake_bot.files = {"big": png(), "small": b"nope"}
    photos = [
        {"file_id": "small", "width": 90, "height": 90},
        {"file_id": "big", "width": 1280, "height": 960},
    ]

    image = save_message(user, {"photo": photos, "caption": "The beach"})

    assert (image.kind, image.body, image.preview_status) == (
        "image",
        "The beach",
        "pending",
    )
    assert image.file.read() == png()


def test_files_are_detected_by_content(user, fake_bot):
    fake_bot.files = {"doc": b"%PDF-1.4 x", "pic": png(), "voice": VOICE}

    pdf = save_message(user, {"document": {"file_id": "doc", "file_name": "paper.pdf"}})
    sent_as_file = save_message(
        user, {"document": {"file_id": "pic", "file_name": "a.png"}}
    )
    voice = save_message(
        user, {"voice": {"file_id": "voice", "mime_type": "audio/ogg"}}
    )

    assert (pdf.kind, pdf.title) == ("file", "paper.pdf")
    assert sent_as_file.kind == "image"
    assert voice.kind == "audio"
    assert voice.metadata["filename"] == "voice message.oga"


def test_a_location_links_to_the_map(user, fake_bot):
    note = save_message(user, {"location": {"latitude": 40.4168, "longitude": -3.7038}})

    assert (note.kind, note.status, note.title) == ("note", "inbox", "Location")
    assert note.body == (
        "[40.4168, -3.7038](https://www.google.com/maps/search/"
        "?api=1&query=40.4168%2C+-3.7038)"
    )


def test_a_venue_keeps_its_name_and_address(user, fake_bot):
    location = {"latitude": 40.4, "longitude": -3.7}
    venue = {
        "location": location,
        "title": "Café Central",
        "address": "Plaza del Ángel 10, Madrid",
        "google_place_id": "ChIJ123",
    }

    note = save_message(user, {"venue": venue, "location": location})

    assert note.title == "Café Central"
    assert note.body == (
        "Plaza del Ángel 10, Madrid\n\n[Open in Google Maps]"
        "(https://www.google.com/maps/search/?api=1&query=Caf%C3%A9+Central"
        "%2C+Plaza+del+%C3%81ngel+10%2C+Madrid&query_place_id=ChIJ123)"
    )


def test_a_contact_keeps_its_name_and_phone(user, fake_bot):
    contact = {
        "phone_number": "+34 600 000 000",
        "first_name": "Ana",
        "last_name": "Ruiz",
    }
    unnamed = {"phone_number": "+34 611 111 111", "first_name": ""}

    note = save_message(user, {"contact": contact})

    assert (note.kind, note.title, note.body) == ("note", "Ana Ruiz", "+34 600 000 000")
    assert save_message(user, {"contact": unnamed}).title == "Contact"


def test_a_poll_keeps_its_question_and_options(user, fake_bot):
    options = [
        {"text": "Red", "voter_count": 3},
        {"text": "*Blue*", "voter_count": 1},
    ]
    poll = {"question": "Favourite colour?", "options": options, "type": "regular"}
    quiz = {
        "question": "2 + 2?",
        "options": [{"text": "3"}, {"text": "4"}],
        "type": "quiz",
        "correct_option_ids": [1],
        "explanation": "Count them",
    }

    note = save_message(user, {"poll": poll})
    quiz_note = save_message(user, {"poll": quiz})

    assert (note.title, note.body) == ("Favourite colour?", "- Red\n- \\*Blue\\*")
    assert quiz_note.body == "- 3\n- 4 (correct answer)\n\nCount them"


def test_a_checklist_keeps_its_tasks_done_or_not(user, fake_bot):
    checklist = {
        "title": "Trip",
        "tasks": [
            {"id": 1, "text": "Passport", "completion_date": 1700000000},
            {"id": 2, "text": "Tickets", "completion_date": 0},
            {"id": 3, "text": "Towel"},
        ],
    }

    note = save_message(user, {"checklist": checklist})

    assert (note.kind, note.title) == ("note", "Trip")
    assert note.body == "- [x] Passport\n- [ ] Tickets\n- [ ] Towel"
    tokens = markdown.parse(note.body)
    checkboxes = [
        t for i in tokens for t in i.children or [] if t.type == "task_checkbox"
    ]
    assert [box.meta["checked"] for box in checkboxes] == [True, False, False]


def test_stickers_become_images_or_files_when_animated(user, fake_bot):
    fake_bot.files = {"static": webp(), "animated": b"\x1f\x8b gzip lottie"}

    static = save_message(user, {"sticker": {"file_id": "static", "emoji": "🙂"}})
    animated = save_message(
        user, {"sticker": {"file_id": "animated", "is_animated": True}}
    )

    assert (static.kind, static.status) == ("image", "inbox")
    assert (animated.kind, animated.metadata["filename"]) == ("file", "sticker.tgs")


def test_what_cant_be_kept(user, fake_bot):
    with pytest.raises(Unsupported):
        save_message(user, {"dice": {"emoji": "🎲", "value": 3}})
    with pytest.raises(bot.FileTooLarge):
        save_message(
            user, {"video": {"file_id": "v", "file_size": bot.MAX_DOWNLOAD + 1}}
        )


def test_album_photos_remember_their_group(user, fake_bot):
    fake_bot.files = {"p": png()}

    image = save_message(
        user,
        {
            "photo": [{"file_id": "p", "width": 4, "height": 4}],
            "media_group_id": "g1",
            "message_id": 7,
        },
    )

    assert image.metadata["telegram_media_group"] == "g1"
    assert image.metadata["telegram_message_id"] == 7


def rich(*blocks):
    return {"rich_message": {"blocks": list(blocks)}}


def paragraph(text):
    return {"type": "paragraph", "text": text}


def html(note):
    env = {"images": {}, "links": {}, "notes": {}, "messages": {}}
    return markdown.render(note.body, env)


def test_a_rich_message_becomes_a_markdown_note(user, fake_bot):
    bold = {"type": "bold", "text": "Ready "}
    link = {"type": "url", "text": "the plan", "url": "https://example.com/a"}
    items = [
        {"label": "1.", "value": 1, "blocks": [paragraph("Draft")]},
        {
            "label": "2.",
            "value": 2,
            "blocks": [
                paragraph("Review"),
                {
                    "type": "list",
                    "items": [{"label": "•", "blocks": [paragraph("Twice")]}],
                },
            ],
        },
    ]
    cells = [
        [{"text": "Plan", "is_header": True}, {"text": "List", "is_header": True}],
        [{"text": "a|b"}, {"text": "26"}],
    ]

    note = save_message(
        user,
        rich(
            {"type": "heading", "size": 2, "text": "9) Steps"},
            paragraph([bold, "to read ", link]),
            {"type": "list", "items": items},
            {"type": "pre", "text": '{"a_b": [1]}', "language": "json"},
            {"type": "table", "cells": cells},
            {"type": "blockquote", "blocks": [paragraph("One"), paragraph("Two")]},
        ),
    )

    assert (note.kind, note.status) == ("note", "inbox")
    assert note.body == (
        "## 9) Steps\n\n"
        "**Ready** to read [the plan](https://example.com/a)\n\n"
        "1. Draft\n2. Review\n\n   - Twice\n\n"
        '```json\n{"a_b": [1]}\n```\n\n'
        "| Plan | List |\n| --- | --- |\n| a\\|b | 26 |\n\n"
        "> One\n>\n> Two"
    )


def test_rich_text_keeps_its_lines_and_is_not_read_as_markup(user, fake_bot):
    text = "Intro\n=====\n2) post_generated / *all*\n- <API key>\n# 5"

    note = save_message(user, rich(paragraph(text)))

    assert html(note) == (
        "<p>Intro<br>\n=====<br>\n2) post_generated / *all*<br>\n"
        "- &lt;API key&gt;<br>\n# 5</p>\n"
    )


def test_rich_text_is_only_escaped_where_it_needs_to_be(user, fake_bot):
    text = "Headers: a > b, 2 - 1 = 1, step 2. [26], snake_case"

    assert save_message(user, rich(paragraph(text))).body == text


def test_a_lone_url_in_a_rich_message_is_a_link(user, fake_bot):
    url = "https://example.com/a_b_"

    link = save_message(user, rich(paragraph({"type": "url", "text": url, "url": url})))

    assert (link.kind, link.url) == ("link", url)


def document(name, **fields):
    file = {"file_id": name, "file_name": name, **fields}
    return {"type": "document", "document": file}


def test_photos_of_a_rich_message_go_in_the_note(user, fake_bot):
    fake_bot.files = {"p": png()}
    photo = {"type": "photo", "photo": [{"file_id": "p", "width": 4, "height": 4}]}

    note = save_message(user, rich(photo, paragraph("The beach")))

    image = NoteImage.objects.get(note=note)
    assert image.unused_since is None
    assert note.body == f"![]({image.src})\n\nThe beach"


def test_files_of_a_rich_message_go_in_the_note(user, fake_bot):
    fake_bot.files = {"a [1].pdf": b"%PDF-1.4 x", "v": b"\0\0\0\x18ftypmp42"}
    video = {"type": "video", "video": {"file_id": "v", "mime_type": "video/mp4"}}

    note = save_message(
        user, rich(paragraph("Read this"), document("a [1].pdf"), video)
    )

    pdf, clip = (
        NoteImage.objects.get(note=note, kind=kind) for kind in ("file", "video")
    )
    assert (
        note.body == f"Read this\n\n![a 1.pdf]({pdf.src})\n\n![video.mp4]({clip.src})"
    )
    # Its first page is still to be made.
    assert pdf.unused_since is None and pdf.status == "pending"
    assert Item.objects.get(owner=user) == note


def test_a_file_too_large_doesnt_lose_the_rest_of_a_rich_message(user, fake_bot):
    large = document("a.pdf", file_size=bot.MAX_DOWNLOAD + 1)

    note = save_message(user, rich(paragraph("Read this"), large))

    assert note.body == ("Read this\n\na.pdf (too large to save, left on Telegram)")
    assert Item.objects.get(owner=user) == note


def test_an_empty_rich_message_cant_be_kept(user, fake_bot):
    with pytest.raises(Unsupported):
        save_message(user, rich({"type": "anchor", "name": "top"}))
