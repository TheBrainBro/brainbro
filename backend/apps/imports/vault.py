"""
Importing an Obsidian vault, uploaded as a zip.

- Folders become collections, nested as they were; what sits in a folder is
  organized into its collection, and what sits at the top of the vault lands
  in the inbox.
- Markdown files become notes named after the file. Files embedded in a
  note (`![[photo.png]]`, `![[talk.mp4]]` or `![](doc.pdf)`) become the
  note's own, as if pasted into it: images show, videos and audio play, the
  rest is a card to download. Files no note embeds become image or file items.
- `.canvas` files (JSON Canvas) become boards. Their files are the imported
  items, and their web links become link items.
- Hidden folders (`.obsidian`, `.trash`) are skipped. Wikilinks between notes
  (`[[Other note]]`) are kept as written.
"""

import json
import posixpath
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from urllib.parse import unquote

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.utils import timezone

from apps.accounts.quota import QuotaExceeded, storage_quota, storage_used
from apps.boards.canvas import from_canvas
from apps.boards.layout import LayoutError, item_ids, validate_layout
from apps.boards.models import Board
from apps.items.capture import normalize_url
from apps.items.models import (
    Collection,
    CollectionItem,
    Item,
    free_name,
    rank_now,
)
from apps.items.note_images import IMAGE_DESTINATION, MAX_IMAGES, source_key
from apps.items.note_links import sync_note_links
from apps.items.notes import save_attachment
from apps.items.tasks import (
    fetch_link_preview,
    fetch_note_links,
    generate_thumbnail,
)
from apps.items.uploads import has_thumbnail, inspect_upload

# Far beyond a real vault; past this the zip is refused.
MAX_FILES = 20_000
# How much larger than the largest zip (IMPORT_MAX_SIZE) its files may be once
# unzipped. A small zip can declare huge files that compress to nothing, and
# each one would be stored; reading never goes past the size a file declares.
MAX_UNZIPPED_RATIO = 10
MAX_NOTE_SIZE = 1024 * 1024
MAX_CANVAS_SIZE = 5 * 1024 * 1024

# `![[target#heading|alias]]`: the target, and what follows the bar.
WIKI_EMBED = re.compile(
    r"!\[\[(?P<target>[^\]|#\n]+)(?:#[^\]|\n]*)?(?:\|(?P<alias>[^\]\n]*))?\]\]"
)
# `|300` or `|300x200` after an image sets its size, not its text.
IMAGE_SIZE = re.compile(r"^\s*\d+(?:x\d+)?\s*$")
FRONT_MATTER = re.compile(r"\A---\r?\n(?P<yaml>.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)


class VaultError(ValueError):
    """The upload can't be imported at all; the message says why."""


@dataclass
class _Note:
    path: str
    text: str
    # What the note is called; its file name when None.
    title: str | None = None
    # (embed span, vault path, alt text) for each file to make the note's own.
    files: list = field(default_factory=list)


def import_vault(owner, source):
    """
    Imports the vault in the zip `source` (a path or file object) for
    `owner`, all or nothing. Returns counts of what was created.
    """
    with open_zip(source) as archive:
        return import_files(VaultImporter, owner, Vault(archive))


def open_zip(source):
    try:
        return zipfile.ZipFile(source)
    except (zipfile.BadZipFile, OSError):
        raise VaultError("This isn't a zip file.") from None


def import_files(importer, owner, vault):
    """Runs `importer` over `vault` in one transaction; its counts."""
    stored = []
    try:
        with transaction.atomic():
            return importer(owner, vault, stored).run()
    except BaseException:
        # The rows rolled back; the files they pointed at did not.
        for file in stored:
            file.delete(save=False)
        raise


class Vault:
    """The vault's files by path, with Obsidian's ways of finding one."""

    def __init__(self, archive):
        self.archive = archive
        entries = [
            info
            for info in archive.infolist()
            if not info.is_dir() and not _hidden(info.filename)
        ]
        if len(entries) > MAX_FILES:
            raise VaultError(f"The vault has more than {MAX_FILES} files.")
        unzipped = MAX_UNZIPPED_RATIO * settings.IMPORT_MAX_SIZE
        if sum(info.file_size for info in entries) > unzipped:
            raise VaultError(
                f"The vault is over {unzipped // (1024 * 1024)} MB once unzipped."
            )
        # A vault zipped as its folder: paths start from inside it.
        tops = {info.filename.split("/", 1)[0] for info in entries}
        prefix = ""
        if len(tops) == 1 and all("/" in info.filename for info in entries):
            prefix = tops.pop() + "/"
        self.files = {info.filename[len(prefix) :]: info for info in entries}
        self.lower = {path.lower(): path for path in self.files}
        self.by_name = defaultdict(list)
        # Shortest path first: that's the one a bare name means.
        for path in sorted(self.files, key=lambda p: (p.count("/"), p)):
            self.by_name[posixpath.basename(path).lower()].append(path)

    def read(self, path):
        return self.archive.read(self.files[path])

    def size(self, path):
        return self.files[path].file_size

    def resolve(self, target, folder=""):
        """The vault path `target` points at from a file in `folder`, or None."""
        target = unquote(target).strip().lstrip("/")
        if not target:
            return None
        names = [target] if posixpath.splitext(target)[1] else [target, f"{target}.md"]
        for name in names:
            for candidate in (posixpath.normpath(posixpath.join(folder, name)), name):
                if found := self.lower.get(candidate.lower()):
                    return found
            if matches := self.by_name.get(posixpath.basename(name).lower()):
                return matches[0]
        return None


def _hidden(path):
    return any(part.startswith(".") or part == "__MACOSX" for part in path.split("/"))


class Importer:
    """What every import shares: counts, jobs for after it commits, the quota."""

    def __init__(self, owner, vault, stored):
        self.owner = owner
        self.vault = vault
        # Files it stores, deleted if the import fails.
        self.stored = stored
        self.counts = defaultdict(int)
        self.after_commit = []
        # One rank for all it makes: on top, and tied, so collections sort by name.
        self.rank = rank_now()
        # Every file it stores has to fit in the owner's quota.
        self.quota = storage_quota(owner)
        self.used = storage_used(owner) if self.quota is not None else 0

    def take(self, size):
        """Counts `size` more bytes stored; the import fails if they don't fit."""
        if self.quota is None:
            return
        if self.used + size > self.quota:
            exceeded = QuotaExceeded(self.used, self.quota)
            raise VaultError(f"{exceeded} Nothing was imported.")
        self.used += size

    def schedule(self):
        for job in self.after_commit:
            transaction.on_commit(job)


class VaultImporter(Importer):
    # Files read as notes, and as boards; the rest are files.
    note_extensions = (".md",)
    board_extensions = (".canvas",)

    def __init__(self, owner, vault, stored):
        super().__init__(owner, vault, stored)
        self.collections = {}
        # Lowercase names in use, by parent. Those it makes start out empty.
        self.taken_names = defaultdict(set)
        self.taken_names[None] = {
            name.lower()
            for name in Collection.objects.filter(owner=owner, parent=None).values_list(
                "name", flat=True
            )
        }
        # Vault paths of the files stored as some note's own.
        self.attached = set()

    def run(self):
        notes, canvases = self._read_texts()
        items = {}
        for note in notes:
            items[note.path] = self._create_note(note)
        # Files only notes show belong to them; anything a canvas shows, or
        # no note took, is an item of its own.
        on_canvas = {
            found
            for canvas in canvases.values()
            for node in _file_nodes(canvas)
            if (found := self.vault.resolve(node["file"]))
        }
        for path in self.vault.files:
            if self._is_text(path) or path in items:
                continue
            if path in self.attached and path not in on_canvas:
                continue
            if item := self._create_upload(path):
                items[path] = item
        for path, canvas in canvases.items():
            self._create_board(path, canvas, items)

        self.schedule()
        return {key: self.counts[key] for key in COUNTS}

    def _is_text(self, path):
        """Whether the file is read as a note or a board, not stored as a file."""
        return extension(path) in self.note_extensions + self.board_extensions

    def _read_texts(self):
        """The vault's notes, and its canvases by path, read and parsed."""
        notes = []
        canvases = {}
        for path in self.vault.files:
            if extension(path) in self.note_extensions:
                if note := self._read_note(path):
                    notes.append(note)
            elif extension(path) in self.board_extensions:
                if (canvas := self._read_canvas(path)) is not None:
                    canvases[path] = canvas
        return notes, canvases

    # Collections

    def _collection(self, folder):
        """The collection for a vault folder, made along with its parents."""
        if not folder:
            return None
        if folder in self.collections:
            return self.collections[folder]
        parent = self._collection(posixpath.dirname(folder))
        taken = self.taken_names[parent.id if parent else None]
        name = free_name(posixpath.basename(folder)[:120], taken)
        taken.add(name.lower())
        collection = Collection.objects.create(
            owner=self.owner, name=name, parent=parent, rank=self.rank
        )
        self.collections[folder] = collection
        self.counts["collections"] += 1
        return collection

    def _place(self, item, path):
        """Organized into its folder's collection, or in the inbox at the top."""
        collection = self._collection(posixpath.dirname(path))
        if collection is not None:
            item.status = Item.Status.ORGANIZED
            item.save(update_fields=["status", "updated_at"])
            CollectionItem.objects.create(item=item, collection=collection)

    # Notes

    def _read_note(self, path):
        if self.vault.size(path) > MAX_NOTE_SIZE:
            self.counts["skipped"] += 1
            return None
        text = self.vault.read(path).decode("utf-8-sig", errors="replace")
        return self._parse_note(path, _front_matter_as_code(text))

    def _parse_note(self, path, text, title=None):
        """The note at `path` with the files it embeds found in `text`."""
        note = _Note(path, text, title)
        folder = posixpath.dirname(path)
        # Only the first ones in a note are kept, as the app does.
        for match in WIKI_EMBED.finditer(text):
            if (path := self._embedded(match["target"], folder)) and len(
                note.files
            ) < MAX_IMAGES:
                alias = match["alias"] or ""
                alt = alias if alias and not IMAGE_SIZE.match(alias) else ""
                # Without text, an image is named after its file; any other
                # file's card shows its file name.
                if not alt and extension(path) in IMAGE_EXTENSIONS:
                    alt = _stem(path)
                note.files.append((match.span(), path, alt))
        for match in IMAGE_DESTINATION.finditer(text):
            target = source_key(match["dest"])
            if "://" in target or target.startswith(("attachments/", "data:")):
                continue
            if (path := self._embedded(target, folder)) and len(
                note.files
            ) < MAX_IMAGES:
                note.files.append((match.span("dest"), path, None))
        return note

    def _embedded(self, target, folder):
        """The vault path of a file a note can hold, or None."""
        path = self.vault.resolve(target, folder)
        if not path or self.vault.size(path) > settings.UPLOAD_MAX_SIZE:
            return None
        # Notes and canvases are embedded as written.
        if self._is_text(path):
            return None
        return path

    def _create_note(self, note):
        title = note.title or _stem(note.path)
        item = Item(owner=self.owner, kind=Item.Kind.NOTE, title=title[:500])
        item.save()
        self.counts["notes"] += 1
        replacements = []
        attached = {}
        for span, path, alt in note.files:
            if path not in attached:
                attached[path] = self._attach(item, path)
            src = attached[path]
            if src is None:
                continue
            if alt is None:  # a Markdown image: only the destination changes
                replacements.append((span, src))
            else:
                replacements.append((span, f"![{_escape(alt)}]({src})"))
        body = note.text
        for (start, end), text in sorted(replacements, reverse=True):
            body = body[:start] + text + body[end:]
        item.body = body
        item.save(update_fields=["body"])
        if sync_note_links(item):
            self.after_commit.append(lambda: fetch_note_links.delay(str(item.id)))
        self._place(item, note.path)
        return item

    def _attach(self, note, path):
        """Stores the file as one pasted into `note`; its `src`, or None."""
        data = self.vault.read(path)
        upload = inspect(data, path)
        if upload is None:
            return None
        self.take(len(data))
        attachment = save_attachment(
            self.owner, ContentFile(data, name=posixpath.basename(path)), upload, note
        )
        self.stored.append(attachment.original)
        self.attached.add(path)
        return attachment.src

    # Uploads

    def _create_upload(self, path):
        if self.vault.size(path) > settings.UPLOAD_MAX_SIZE:
            self.counts["skipped"] += 1
            return None
        data = self.vault.read(path)
        upload = inspect(data, path)
        if upload is None:
            self.counts["skipped"] += 1
            return None
        self.take(len(data))
        item = Item(
            owner=self.owner,
            kind=upload.kind,
            metadata=upload.metadata,
            title="" if upload.kind == Item.Kind.IMAGE else upload.metadata["filename"],
        )
        if has_thumbnail(item):
            item.preview_status = Item.PreviewStatus.PENDING
            self.after_commit.append(lambda: generate_thumbnail.delay(str(item.id)))
        item.file.save(f"upload.{upload.extension}", ContentFile(data), save=False)
        self.stored.append(item.file)
        item.save()
        self.counts["images" if upload.kind == Item.Kind.IMAGE else "files"] += 1
        self._place(item, path)
        return item

    # Boards

    def _read_canvas(self, path):
        if self.vault.size(path) > MAX_CANVAS_SIZE:
            self.counts["skipped"] += 1
            return None
        try:
            data = json.loads(self.vault.read(path).decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError):
            self.counts["skipped"] += 1
            return None
        if not isinstance(data, dict):
            self.counts["skipped"] += 1
            return None
        return data

    def _create_board(self, path, canvas, items):
        links = {}

        def item_for(node):
            if node.get("type") == "file" and isinstance(node.get("file"), str):
                found = self.vault.resolve(node["file"])
                item = items.get(found) if found else None
                return str(item.id) if item else None
            url = (
                normalize_url(node.get("url") or "")
                if isinstance(node.get("url"), str)
                else None
            )
            if not url:
                return None
            if url not in links:
                links[url] = self._create_link(url, path)
            return str(links[url].id)

        try:
            layout = validate_layout(from_canvas(canvas, item_for))
        except LayoutError:
            self.counts["skipped"] += 1
            return
        board = Board.objects.create(
            owner=self.owner, title=_stem(path)[:200], layout=layout, rank=self.rank
        )
        placed = item_ids(layout)
        board.items.set(placed)
        # As when placed on a board by hand: they leave the inbox.
        Item.objects.filter(id__in=placed, status=Item.Status.INBOX).update(
            status=Item.Status.ORGANIZED, updated_at=timezone.now()
        )
        self.counts["boards"] += 1

    def _create_link(self, url, canvas_path):
        item = Item.objects.create(
            owner=self.owner,
            kind=Item.Kind.LINK,
            url=url,
            preview_status=Item.PreviewStatus.PENDING,
        )
        self.after_commit.append(lambda: fetch_link_preview.delay(str(item.id)))
        self.counts["links"] += 1
        self._place(item, canvas_path)
        return item


COUNTS = ("notes", "images", "files", "links", "boards", "collections", "skipped")
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".heic", ".heif"}


def extension(path):
    return posixpath.splitext(path)[1].lower()


def _file_nodes(canvas):
    nodes = canvas.get("nodes")
    return [
        node
        for node in (nodes if isinstance(nodes, list) else [])
        if isinstance(node, dict)
        and node.get("type") == "file"
        and isinstance(node.get("file"), str)
    ]


def inspect(data, path):
    file = ContentFile(data, name=posixpath.basename(path))
    try:
        return inspect_upload(file)
    except ValueError:
        return None


def _front_matter_as_code(text):
    """
    Obsidian's properties as a YAML code block, so they read as such instead
    of a rule and a heading. A BrainBro export's own front matter is dropped.
    """
    match = FRONT_MATTER.match(text)
    if not match:
        return text
    rest = text[match.end() :].lstrip("\n")
    lines = match["yaml"].splitlines()
    if any(line.startswith("id: ") for line in lines) and any(
        line.startswith("kind: ") for line in lines
    ):
        return rest
    return f"```yaml\n{match['yaml']}\n```\n\n{rest}"


def _stem(path):
    return posixpath.splitext(posixpath.basename(path))[0]


def _escape(text):
    return text.replace("[", r"\[").replace("]", r"\]")
