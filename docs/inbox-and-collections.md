# Inbox and collections

**Drop it now, sort it later.** Everything you capture lands in the inbox, with nothing to
decide first. Sorting it is a separate step, for when you feel like it: into a collection, onto
a board, or out of the way in the archive.

## Capturing

- **The box in the inbox**: type and press Enter. A web address on its own becomes a link,
  anything else a note. For a longer note, *New note* (or `N`) opens the editor.
- **Pasting or dropping**: text, links and files, with no box involved. Several images together
  become one [album](albums.md).
- **Recording**: *Voice note*, under the box. See [Audio](audio.md).
- **From your phone**: the share sheet or the quick capture. See
  [Install on a phone](pwa.md).
- **From Telegram**: send or forward it to your bot. See [Telegram bot](telegram.md).
- **From an AI assistant**: ask it to save something. See [AI assistants](mcp.md).

With a collection open, its box, pastes and drops go into that collection instead of the inbox.
With a board open, what you paste or drop on the canvas goes onto the board (on a phone, where
boards are read-only, into the inbox).

## Where an item is

An item is in one of three places:

- **Inbox**: new, waiting to be sorted.
- **Organized**: it has a home, in one or more collections or on a board.
- **Archived**: kept, but out of the way, in the **Archive** tab next to the inbox. Search still
  finds it.

| What you do | Where the item goes |
|---|---|
| Organize it into a collection | Organized. It also stays in the collections it was in. |
| Place it on a board | Organized, if it was in the inbox. |
| Take it out of its last collection | The top of the inbox, if it is on no board. Otherwise it stays organized. |
| Take it off a board, or delete the board | The top of the inbox, if it was organized and is in no collection and on no other board. Otherwise it stays where it is. |
| Archive it | Archived. It leaves its collections. |
| Move it to the inbox | The top of the inbox. It leaves its collections. |

Archiving an item or moving it to the inbox doesn't take it off its boards. Right after either
one, *Undo* puts it back where it was, collections included. There is no *Undo* if any of the
items was organized only on a board, in no collection.

Deleting is something else: see [Deleted](deleted.md).

## Collections

A collection gathers what belongs together. Each one is of a kind:

| Kind | What it is | For example |
|---|---|---|
| **Project** | A goal with an end | Trip to Lisbon |
| **Area** | An ongoing responsibility | Home, Health |
| **Resource** | A topic of interest | Recipes, Typography |

The kind is a label to tell them apart: all three work the same, and you can change it later.

- **Making one**: *New collection* in Collections, or type a new name in an item's *Organize*
  menu, which makes a resource at the top level.
- **Nesting**: a collection can sit inside another, like folders. Each one shows the items put
  in it, not those of the collections inside.
- **Names**: two collections in the same place can't share a name. In different places they can.
- **Several at once**: an item can be in as many collections as you like. It is the same item in
  all of them, not a copy.
- **Deleting one**: it goes to [Deleted](deleted.md) with the collections inside it and the items
  that are only in them. Items also in another collection or on a board stay where they are.

## A collection or a board?

- A **collection** is a list: use it to keep things together and find them later.
- A [board](boards.md) is a canvas: use it when where things sit and what connects them matters,
  as in planning or comparing.

You don't have to choose: an item can be in collections and on boards at the same time.

## API

| Method | Path | |
| --- | --- | --- |
| `POST` | `/api/items/capture/` | `{"text", "kind"?, "collection"?}`, or a multipart `file` with `collection`?. `kind: "note"` keeps the text as written, even if it is an address. With `collection` (an id) the item goes there, organized. |
| `GET` | `/api/items/?status=inbox` | What is in the inbox. Also `organized` and `archived`; `?collection=<id>` lists a collection. |
| `POST` | `/api/items/triage/` | `{"ids": [...], "action", "collections"?}`, up to 500 items. `action` is `organize`, `unorganize` (both need `collections`), `archive`, `inbox` or `delete`. |
| `POST` | `/api/items/<id>/move/` | `{"after", "collection"?}`: sorts by hand, right after another item (`null` for the top), in the inbox or in a collection. |
| `GET`, `POST` | `/api/collections/` | Lists them, or makes one: `{"name", "kind"?, "parent"?, "color"?, "icon"?}`. `kind` is `project`, `area` or `resource` (the default). |
| `PATCH`, `DELETE` | `/api/collections/<id>/` | Changes it, or moves it to [Deleted](deleted.md) with the collections inside it and the items only in them. |
| `POST` | `/api/collections/<id>/move/` | `{"parent", "after"?}`: puts it inside another (`null` for the top level), right after a collection there. |

## How it works

- `Item.status` is `inbox`, `organized` or `archived`. `Item` and `Collection` are in
  `backend/apps/items/models.py`.
- `triage` and `place_captured`, in `backend/apps/items/views.py`, apply what you do to an item
  and where a capture goes. The assistants' tools use them too.
- `save_layout`, in `backend/apps/boards/views.py`, organizes what is placed on a board in the
  app, and `add_items`, in `backend/apps/boards/placing.py`, what an assistant places.
  `back_to_inbox_if_unplaced`, next to `save_layout`, sends back to the inbox what was taken off
  and would show up nowhere else.
- The inbox is sorted by `Item.inbox_rank` and a collection by `CollectionItem.rank`, highest
  first. Both start as the current time, so what is new goes on top.
