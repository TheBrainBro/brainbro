# Live note editing

A note open in several places at once (a laptop, a phone, a board card, an
assistant's edit) is one shared document: everyone's edits merge on their
own, each session shows who else is present, and no one
ever has to pick a version.

## Writing a note

Full-page notes open in the Tiptap visual editor. Type `/` at the start of a
block to pick a heading, list, task, quote, code block or divider. Filter by
typing, move with the arrow keys, press Enter to insert or Escape to dismiss.
Select text for bold, italic, strikethrough or inline code. Type `[[` to link
another note: pick its title from the list, or finish typing `[[Title]]`. A
link reads as its text; Cmd-click (Ctrl-click) opens the note, and a link to no
note shows muted.

Hover a block to see **+** and the six-dot handle. On narrow screens the
controls above the note follow the block you tap. **+** opens the same menu
to insert below that block. Drag the handle to a line between blocks, or
focus it and press ↑ or ↓. Lists, quotes and code blocks move as a unit.
When the first line is the note title, it stays at the top.

Choose **Edit as Markdown** in the note's **⋯** menu to edit the source
directly; **Edit visually** switches back. The browser remembers your choice.
A note with images, attachments, embeds, HTML, tables, footnotes, link
definitions or frontmatter opens in the source editor, without changing that
preference: the menu says why. So does a note with Markdown the visual editor
would write differently (`*` bullets, `__bold__`); **Edit visually** still
opens it after a confirmation, and its formatting is rewritten the next time
you type (History keeps the version before), but never its text. Blank
lines at the end of a note are kept as they are.
Pasting or dropping a file also switches to source for the upload. Board cards
use the compact source editor.

## How it works

Edits travel as small operations instead of the whole text, and merge as a
CRDT ([Yjs](https://yjs.dev)):

- **Browser** (`frontend/src/notes/live.ts`): a `Y.Doc` per open note, bound to
  the same Markdown `Y.Text` in both editors. Tiptap batches Markdown work once per
  animation frame. It reuses unchanged blocks and parses the blocks around
  incoming changes, checking the result against the full Markdown. If both
  editors write in the same frame, `LiveNote.setText` maps the local edits
  over the incoming changes before applying them to `Y.Text`. An incoming
  change that doesn't read back yet (someone typing `**` in Markdown) waits
  the same way, with local edits mapped over it, until a later one does; after
  a few seconds without one, the note moves to the Markdown editor at the same
  place. Saving, switching
  editors and leaving the page flush pending edits immediately. CodeMirror
  uses `y-codemirror.next`. Both editors show the others' cursors and publish
  their own the same way, as positions in the Markdown, so people see each
  other whichever editor they use. The document is synced over a WebSocket
  (`y-websocket`) and kept on the device in IndexedDB (`y-indexeddb`), so edits
  made offline merge when it reconnects. Undo (Cmd+Z) undoes this session's
  edits only.
- **Server** (`backend/apps/collab`): `GET /api/live/notes/<id>` upgrades to a
  WebSocket, served by uvicorn next to Django (`config/asgi.py` sends
  WebSockets to `apps.collab.asgi`). It needs the session cookie, sent from
  this site, for one of the user's own notes. That is checked again every
  minute while it stays open: signing out, a changed password or a disabled
  account close it, and the editor stops editing. Each `api` process keeps one
  document per open note in memory (`rooms.py`, with `pycrdt`), and the
  processes keep each other up to date through Redis pub/sub, one channel per
  note (`relay.py`).
- **Database**: the document is stored in `NoteDocument`, beside the note, so
  edits made apart (offline, or while the note was closed) still merge. The
  merged Markdown is written to `Item.body` a few seconds after it changes
  and when the last session leaves, so search, embeddings, the graph, exports
  and MCP read the note as before.

Only the server builds a document from Markdown, once per note: two documents
built apart from the same text would merge into it twice. Whatever writes the
body outside the document (an assistant's `edit_note`, the REST API from an
older app still cached on a device) calls `documents.body_written`, which
merges the change in as an edit and sends it to open sessions; an assistant's
edit shows its name and cursor on what it wrote. Anything else that writes the
body is noticed the next time the document is opened or saved.

## Names

For now one person has several sessions, so each shows as its device and
browser ("Chrome on Mac"), with a color picked once per device. Assistants
show their name.

## Not yet

- Boards: the same approach (a shared map for the layout), in its own issue.
- Sharing notes between accounts: access is checked per note on connect
  (`asgi.can_open`), today the owner only.
