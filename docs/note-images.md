# Images and files in notes

A note's images show inside it, in the editor and on its cards, without the app ever loading
them from where the Markdown points: that would tell the site whenever the note or the inbox is
open. The app shows a copy it keeps instead. The Markdown is never rewritten: each copy is a
`NoteImage` row found by the image's `src`, read the way markdown-it reads it (unescaped and
URL-normalized, `<a b.png>` is `a%20b.png`), by the server (`markdown-it-py`) and the frontend
(`imageKey` in `lib/markdown.ts`) alike.

## Remote images

`![alt](https://…)` in a saved note (any save or capture that changes the body):

- A new `src` gets a pending row, and `fetch_note_images` fetches it in the background through
  `safe_http`, re-encoded as a bounded WebP like link previews (raster only, 10 MB, 40 Mpx).
  Temporary errors retry three times; after that, or on a final error, the image is `failed`
  and stays so until it is taken out of the note and put back.
- An image already stored is never fetched again; one taken out of the note is deleted, copy
  included, on that save.
- Only the first 50 images of a note are stored; the rest show their alt text.

## Pasted and dropped files

Any file pasted or dropped into the editor uploads to `POST /api/note-images/` and is linked
where it was put, as `![name](attachments/<id>.<ext>)`: written as an image whatever it is, so
the Markdown stays plain. What it is comes from its content, as for any upload, and is kept as
the row's `kind`:

| Kind | What shows |
| --- | --- |
| `image` (raster, `IMAGE_TYPES`) | The image, from a bounded WebP made by `make_note_image_display` |
| `video` (MP4, WebM, QuickTime, Ogg) | A player |
| `audio` (as for audio items) | A player |
| `file` (anything else, SVG included) | A card with its name and size, to download; a PDF's card also shows its first page, rendered in the background by `make_note_image_display` |

A placeholder holds the spot while they upload, and each shows from the device until the note
knows the stored one. An image's alt text is its file name without the extension; other files
keep it, as their card shows the name. A PDF's card shows only its name while its first page
is pending, and stays that way if the PDF can't be read (broken or encrypted).

- Up to `UPLOAD_MAX_SIZE` (50 MB by default), like any upload. A dropped folder goes to the
  inbox as anywhere else. Text copied together with a picture of it (a spreadsheet, a
  document) pastes as text.
- The upload is kept as it came and served from `original`: only raster images inline, the
  rest as a download (players still play it, in parts, with HTTP ranges), with `nosniff` and a
  sandbox CSP, so nothing uploaded runs as a page.
- They are not items: they don't show in the inbox, lists, search or boards.
- An upload belongs to no note until a note saves the link to it, or makes it its page's image
  (a cover needn't be in the text, see [public-notes.md](public-notes.md)). Once no note uses it
  (taken out, another cover chosen, or never saved) it is kept for 7 days, so undo brings it back, then
  `delete_unused_note_images` (daily, from beat) deletes it. Cut from one note and pasted into
  another, it moves with the link.

## What shows

| State | Editor and cards |
| --- | --- |
| Ready | The stored copy, lazy-loaded on cards |
| Pending | The alt text, faded; lists, boards and the open note poll until it's ready |
| Failed | The alt text, struck through, with "Couldn't load this image" |
| Not stored (past 50, other schemes) | The alt text |

In the editor, the line under the cursor shows its Markdown instead, as everything else does.

## API

| Method | Path | |
| --- | --- | --- |
| `GET` | `/api/items/<id>/` | Notes carry `images`: `{"<src>": {"status", "url"}}`; files add `kind`, `file_url`, `filename`, `mime` and `size`. |
| `POST` | `/api/note-images/` | Multipart `file`. Returns `{id, src, status, url, kind}`; link it as `src`. |
| `GET` | `/api/note-images/<id>/file/` | An image's display copy (WebP), or the first page of a PDF, for its owner only. Immutable: the URL changes with the file. |
| `GET` | `/api/note-images/<id>/original/` | A pasted upload as it came, in parts if asked, for its owner only. |

## Export

Copies of remote images go in `notes/images/<note>/01.webp`… in order, and the note's `.md`
points at them; pasted images and files go in `notes/attachments/`, where the note already
points. Importing a BrainBro export brings them back.
`items.json` keeps the body as written, plus `images: [{src, path}]`. See
[export.md](export.md).
