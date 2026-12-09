# Deleted

Deleting is never immediate. What you delete, in the app or through an assistant, goes to
**Deleted** and waits there for 30 days: you can restore it in that time, and after that it is
deleted for good, with its files and its version history.

## What can be deleted

- **An item**: a note, link, image, recording or file. It disappears from the inbox, the
  archive, collections, boards, search, the graph and the assistants' tools, but keeps its
  content, files and history.
- **An album**, with its images: they go together and come back together. An image deleted on
  its own from an album goes back into it when restored, if the album is still there.
- **A collection**, with the collections inside it and the items only in them. Items also in
  another collection, or on a board, stay where they are and just leave it.

## The Deleted view

The **Deleted** tab, next to **Inbox** and **Archive**, lists what was deleted, newest first:
what it was, when it was deleted, by whom (you, or the assistant's name) and when it goes for
good. Each one has **Restore** and **Delete forever**, and **Delete all forever** deletes
everything in it for good. Right after deleting items, the toast's **Undo** restores them.

## Restoring

Restoring puts things back where they were:

- An item goes back to its collections, its album and its status (inbox, organized or
  archived), in the same place in the inbox. A collection deleted since is skipped; an
  organized item left with no collection goes back to the top of the inbox.
- It does not go back on its boards: deleting takes it off them, with its connections.
- A published note comes back **unpublished**. It keeps its address, so publishing it again
  brings back the same URL; no other note can take that address while it is in Deleted.
- A collection goes back inside its parent with everything it took. If the parent is gone it
  goes to the top, and if a collection there now has its name, it is numbered ("Work 2").

What is in Deleted still counts toward your storage quota, since its files are still on
disk. To free the space now, delete it forever.

## For assistants (MCP)

An assistant with the Delete permission can delete items with the `delete` tool. What it
deletes goes to Deleted too, like anything deleted in the app, and can be restored for 30
days. The permission starts off for connected apps; see [MCP](mcp.md#permissions).

## API

In the API and the code, Deleted is called the trash.

| Method | Path | |
| --- | --- | --- |
| `POST` | `/api/items/triage/` | `{"ids": [...], "action": "delete"}` moves items to the trash. Returns `{"deleted": n, "trash": [entry ids]}`, to undo it. |
| `DELETE` | `/api/items/<id>/` | Moves one item to the trash. |
| `DELETE` | `/api/collections/<id>/` | Moves a collection to the trash, with the collections inside it and the items only in them. |
| `GET` | `/api/trash/` | What is in the trash, newest first (paginated). |
| `POST` | `/api/trash/<id>/restore/` | Puts it back. Returns `{"items": [ids restored]}`. |
| `DELETE` | `/api/trash/<id>/` | Deletes it for good. |
| `POST` | `/api/trash/empty/` | Deletes everything in the trash for good. Returns `{"deleted": n}`. |

An entry has `id`, `kind` (an item's kind, or `collection`), `title`, `deleted_at`,
`expires_at`, `deleted_by`, `deleted_via` and `deleted_logo` (who deleted it, as in
[Who made an item](origin.md)), `item_count` and `collection_count` (everything it holds,
itself included).

## How it works

See `backend/apps/items/trash.py`.

- Each deletion is one `TrashEntry`. What it took points at it (`Item.trash`,
  `Collection.trash`), and the default managers (`Item.objects`, `Collection.objects`, and
  every related manager) leave it out, so every list, search and tool skips it without a
  filter of its own. `Item.everything` and `Collection.everything` include it.
- Its rows in collections and on boards are deleted, so no query that joins through them sees
  it. The entry keeps them in `state`, with each item's status, inbox place and album, and
  restoring puts back the ones whose item and collection both exist. Board nodes are not
  kept.
- What reads the disk or claims ids uses the base manager, so what is deleted still counts there:
  the storage quota, public addresses (slugs) and import ids.
- A note's revisions stay with it, out of reach of the history API until it is restored.
- `apps.items.tasks.empty_old_trash` runs daily from beat and deletes entries older than 30
  days. Deleting an entry deletes what it took, and their files with them.
