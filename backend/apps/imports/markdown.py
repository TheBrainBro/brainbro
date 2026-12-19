"""
Importing a folder of Markdown, text and HTML files, uploaded as a zip: what
most note apps export to, and what a folder of notes on disk already is.

It works as an Obsidian vault does (`vault.py`): folders become collections,
what sits at the top lands in the inbox, files a note embeds become its own
and the rest are items. On top of that:

- `.md`, `.markdown` and `.txt` files are notes titled with the file name.
- `.html` and `.htm` files are notes too, turned into Markdown: titled with
  their `<title>` (or first `<h1>`, or the file name), with only what the page
  shows. Images they show from the zip become the note's own.
- Links between notes by file (`[text](Other note.md)`, `<a href="b.html">`)
  become links by title (`[[Other note|text]]`), as notes link here.
- There are no canvases: a `.canvas` file is a file like any other.
"""

import posixpath
import re

from bs4 import BeautifulSoup
from markdownify import MarkdownConverter

from .vault import (
    MAX_NOTE_SIZE,
    VaultImporter,
    _front_matter_as_code,
    _stem,
    extension,
)

HTML_EXTENSIONS = (".html", ".htm")
# A page carries markup, styles and scripts; what is left is far smaller.
MAX_HTML_SIZE = 5 * 1024 * 1024
# Tags whose content a reader never sees.
HIDDEN_TAGS = ("head", "script", "style", "noscript", "template", "iframe", "svg")

# `[text](destination "title")`, not an image: a link to follow.
MARKDOWN_LINK = re.compile(
    r"(?<!!)\[(?P<text>(?:[^\]\\\n]|\\.)*)\]"
    r"\(\s*(?P<dest><[^>\n]*>|[^\s)]+)(?:\s+\"[^\"\n]*\")?\s*\)"
)
# What a wikilink can't hold.
WIKILINK_BREAKERS = re.compile(r"[\[\]|#]")
BLANK_LINES = re.compile(r"\n{3,}")


class MarkdownImporter(VaultImporter):
    note_extensions = (".md", ".markdown", ".txt") + HTML_EXTENSIONS
    board_extensions = ()

    def _read_texts(self):
        """Every note read first, so links can name the note they point at."""
        texts = {}
        for path in self.vault.files:
            if extension(path) in self.note_extensions:
                if (read := self._read_text(path)) is not None:
                    texts[path] = read
        titles = {path: title or _stem(path) for path, (title, _) in texts.items()}
        notes = [
            self._parse_note(path, self._link_notes(text, path, titles), title)
            for path, (title, text) in texts.items()
        ]
        return notes, {}

    def _read_text(self, path):
        """The note's title (None for its file name) and Markdown, or None."""
        is_html = extension(path) in HTML_EXTENSIONS
        if self.vault.size(path) > (MAX_HTML_SIZE if is_html else MAX_NOTE_SIZE):
            self.counts["skipped"] += 1
            return None
        data = self.vault.read(path)
        if is_html:
            title, text = html_to_markdown(data)
        else:
            title = None
            text = data.decode("utf-8-sig", errors="replace")
            text = _front_matter_as_code(text)
        if len(text.encode()) > MAX_NOTE_SIZE:
            self.counts["skipped"] += 1
            return None
        return title, text

    def _link_notes(self, text, path, titles):
        """Links to other notes in the zip, by file, as links by title."""
        folder = posixpath.dirname(path)

        def replace(match):
            destination = match["dest"]
            if destination.startswith("<") and destination.endswith(">"):
                destination = destination[1:-1]
            target = destination.split("#", 1)[0]
            if not target or "://" in target or target.startswith("mailto:"):
                return match[0]
            found = self.vault.resolve(target, folder)
            title = titles.get(found) if found else None
            if not title or WIKILINK_BREAKERS.search(title):
                return match[0]
            label = match["text"].strip()
            if not label or label == title or WIKILINK_BREAKERS.search(label):
                return f"[[{title}]]"
            return f"[[{title}|{label}]]"

        return MARKDOWN_LINK.sub(replace, text)


def html_to_markdown(data):
    """A page's title (or None) and what it shows, as Markdown."""
    soup = BeautifulSoup(data, "html.parser")
    title = _text_of(soup.title) or _text_of(soup.find("h1")) or None
    for tag in soup.find_all(HIDDEN_TAGS):
        tag.decompose()
    # Images written into the page itself would fill the note with base64.
    for image in soup.find_all("img", src=re.compile(r"^\s*data:", re.I)):
        image.decompose()
    # A space would end the destination in Markdown; files are found decoded.
    for tag, attribute in (("img", "src"), ("a", "href")):
        for element in soup.find_all(tag, **{attribute: True}):
            element[attribute] = element[attribute].strip().replace(" ", "%20")
    converter = MarkdownConverter(heading_style="ATX", bullets="-", escape_misc=False)
    text = converter.convert_soup(soup.body or soup)
    text = BLANK_LINES.sub("\n\n", text).strip()
    return title, f"{text}\n" if text else ""


def _text_of(tag):
    return " ".join(tag.get_text(" ").split()) if tag else ""
