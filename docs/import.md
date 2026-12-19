# Import

Settings, Import takes a zip of one of three kinds, each with its own card:

- **A BrainBro export** (the zip from Settings, Export, see [export.md](export.md)),
  to take a brain from one BrainBro to another, for example from a Docker install
  to the Umbrel app. Everything comes back as it was.
- **An Obsidian vault**, zipped. The other direction needs nothing special: the
  full export opens as a vault, boards included as `.canvas` files.
- **A folder of Markdown, text and HTML files**, zipped: what most note apps
  export to, and what a folder of notes on disk already is.

A vault and an export are told apart by what the zip holds; a folder of
Markdown and HTML says so when it is uploaded. All of them are uploaded and run
the same way (see [How it runs](#how-it-runs)).

## From a BrainBro export

A zip with `items.json` and `collections.json` at its top (or inside its one
folder, as exports come) is a BrainBro export, and is read from those records
instead of its Markdown files, so nothing is lost on the way
(`apps/imports/brainbro.py`, format in
[`apps/exports/README.md`](../backend/apps/exports/README.md)):

- **Items** keep their kind, status (inbox, organized, archived), title, body,
  URL, metadata, collections and their created and updated dates; in the inbox
  they sort where they did.
  - **Links** stay links, with their preview image and metadata. Only a link
    that had no preview fetched yet gets one fetched here.
  - **Uploads** (images, files, recordings) are their original files, checked
    as any upload is; thumbnails are made again in the background. An upload
    whose file isn't in the export is skipped.
  - **Albums** keep their images in order.
  - **Notes** get back their pasted images and the copies of their web images,
    so those aren't fetched again; web images the export had no copy of are
    fetched as for any note. Wikilinks keep working: they resolve by title.
- **Collections** keep their kind, color, icon, image and nesting. A
  collection with the same name (in any case) at the same level as one you
  already have is merged into yours, which keeps its own look.
- **Boards** come from `boards/<board>.json`, the full canvas: pen drawings,
  dashed lines and natural sizes included, pointing at the imported items.
  Items that aren't in the export are left out, with their connections. The
  `.md` and `.canvas` copies are not read.
- **Ids:** everything keeps its id when no one on this server has it yet;
  otherwise it gets one made from the old id and your account, the same on
  every import. Something whose id you already have is already here (imported
  before, never deleted, or in [Deleted](deleted.md)) and is left as it is,
  counted as `existing`. So importing the same export twice adds nothing, and
  importing it after deleting a few things for good brings back just those.
- **Versions:** an export with a newer `export_version` than this server
  writes is refused, asking to update the server first.
- **Not in an export, so not imported:** version history, public pages and
  blogs, API tokens and Telegram. The result says so. Moving a whole server
  (every user and all of that) is a database backup ([backups.md](backups.md)).

## From an Obsidian vault

- **Folders** become collections, nested as they were. A collection is only
  made for a folder that ends up holding something (a folder with nothing but
  files that notes embed doesn't get one). A top-level folder whose name is
  already taken at the top of your collections gets ` 2`, ` 3`… (collections
  side by side can't share a name).
- **Where things land:** what sits in a folder is organized into its
  collection; what sits at the top of the vault lands in the inbox.
- **Markdown files** become notes, titled with the file name.
  - Files a note embeds (`![[photo.png]]`, `![[photo.png|The beach]]`,
    `![](assets/photo.png)`, `![[talk.mp4]]`, `![](docs/paper.pdf)`) become
    the note's own, as if pasted into it, and the note links them as
    `attachments/<id>.<ext>`: images show, videos and audio play, any other
    file is a card to download. `|300` sizes and `#page` anchors are dropped;
    any other text after the bar becomes the image's alt text or the card's
    name (without it, an image is named after its file and a card shows the
    file name). Only the first 50 in a note go in it, and only files up to
    the upload limit; the rest become items of their own.
  - Properties (the YAML front matter) become a `yaml` code block at the top,
    so they stay readable. The front matter of a BrainBro export's own notes
    (with `id` and `kind`) is dropped.
  - Wikilinks between notes (`[[Other note]]`), embedded notes
    (`![[Other note]]`) and canvases, and embeds of files that aren't in the
    vault are kept as written.
- **Other files** become image, audio or file items, detected by content as
  any upload is: whatever no note embeds.
- **Canvases** (`.canvas`, [JSON Canvas](https://jsoncanvas.org/spec/1.0/))
  become boards named after the file (see `apps/boards/canvas.py`):
  - `file` nodes are the imported items. A file a canvas shows becomes an
    item even if a note embeds it too.
  - `link` nodes become link items, placed like a file in the canvas's folder,
    with their preview fetched in the background.
  - `text` nodes, and files or links that couldn't be found, become sticky
    notes. `group` nodes become frames, nested by which box holds which.
  - Items on a board leave the inbox, as when placed by hand.
  - Preset colors map to the board's palette; an arrow only at the start of
    an edge turns the edge around.
- **Skipped:** hidden folders and files (`.obsidian`, `.trash`, `.DS_Store`),
  `__MACOSX`, files over `UPLOAD_MAX_SIZE`, notes over 1 MB, canvases over
  5 MB or that aren't JSON. The result counts what was skipped.

A vault zipped as its folder (`My vault/…`) or from inside it both work.

## From a folder of Markdown and HTML

Read as an Obsidian vault is (folders, where things land, embedded files,
other files and what is skipped all work the same,
`apps/imports/markdown.py`), with these differences:

- **Notes** are `.md`, `.markdown`, `.txt`, `.html` and `.htm` files. Markdown
  and text files are titled with the file name.
- **HTML pages** are turned into Markdown: headings, lists, tables, links,
  code and quotes. The title is the page's `<title>`, or its first `<h1>`, or
  the file name. What a reader never sees (`<head>`, scripts, styles, frames,
  inline SVG) is dropped, and so are images written into the page itself
  (`data:`). Images it shows from the zip become the note's own. Pages over
  5 MB, or over 1 MB once turned into Markdown, are skipped.
- **Links between notes by file** (`[text](Other note.md)`,
  `<a href="other.html">`) become links by title (`[[Other note|text]]`), so
  they keep working here (see [wikilinks.md](wikilinks.md)). The `#anchor`
  part is dropped. Links to files that aren't notes, or to the web, stay as
  written.
- **No canvases:** a `.canvas` file is a file like any other.

## How it runs

- `POST /api/imports/` with the zip as `file` (multipart), and `source`
  `markdown` for a folder of Markdown and HTML; without it (or with `obsidian`
  or `brainbro`) the zip is told apart by its files. The import's `source`
  (`brainbro`, `obsidian` or `markdown`) says what the zip was taken for. It must be a zip of
  at most `IMPORT_MAX_SIZE` (100 MB by default, Cloudflare's cap), whose files
  (hidden ones aside) add up to at most 10 times that once unzipped, so a small
  zip can't fill the disk. Answers 202
  with the import, or 409 while another one is running (one pending for over
  the time limit counts as stuck).
- The Celery task `apps.imports.tasks.run_import` reads the zip from storage
  and imports everything **in one transaction**: if anything goes wrong,
  nothing is created, and the files already stored are deleted. Thumbnails,
  link previews and note image copies are queued once it commits.
- With a storage quota (`STORAGE_QUOTA`, see [deployment.md](deployment.md#storage-quota)),
  the zip itself doesn't count, but every image and file it stores does: if one doesn't fit
  in what is left, the import fails and nothing is imported. With nothing left at all, the
  upload is refused straight away.
- The zip is deleted once read, whatever the outcome. The import keeps
  `counts` (`notes`, `images`, `files`, `links`, `albums`, `boards`,
  `collections`, `existing`, `skipped`) or an `error` to show. The Settings
  page shows each kind's last import in its own card.
- `GET /api/imports/` (newest first) or `/api/imports/<id>/`. The dialog
  polls while `status` is `pending`, and refetches everything when the import
  is done.

Importing the same vault twice imports it twice: nothing is matched against
what's already there. A BrainBro export is matched by its ids (see above).
