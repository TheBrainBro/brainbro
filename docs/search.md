# Search

⌘K (Ctrl+K elsewhere), or the search button in the top bar, opens a palette from any screen,
text fields included. It finds boards and collections by name, and items by what they say:
titles, note text, URLs, link previews (title, description, site, author) and file names. With search inside files on, the contents of documents, images and recordings are searchable too.

## Matching

- Items with every word of the query, in any order, come first. Then come items with only
  some of the words, so natural queries ("notes about the trip to Paris") still find
  something. Words shorter than three letters ("a", "to", "de") only make a match when every
  word is there, and don't count in the order: they are in almost everything. Case and accents don't matter:
  `cafe` finds "Café".
- Words match inside longer ones too (`kube` finds "Kubernetes", `example.com/po` a URL), so
  results show up while a word is still being typed.
- **Typos**: a word of four letters or more that appears nowhere as written is taken for a typo
  and matches similar words instead (`kubernets`, `mardown`). A word that does appear is only
  matched as written, so `paris` doesn't bring up "parts" when there are notes about Paris.
- **Meaning**: items about the same thing match without sharing a word, in Spanish, English
  and other languages: "notes about the trip to Paris" finds "Vacaciones en Francia". New or
  edited text is found by meaning within a minute (by its words right away).
- Archived items are included, marked *Archived*. An album's images show up as their album,
  and opening it starts on the image that matched.

## Finding a page, photo or spoken phrase

Search for a phrase you remember, such as `delivery window`. The palette shows the
surrounding text for each match. Choose a result to open the matching PDF page, see the
photo, scroll to the passage in a text file, or play the recording from the matched word.
If the phrase occurs more than once in a recording, the timestamps let you choose which
occurrence to hear. The viewer arrows move between files. Reopening the palette lets you choose another match in the same file.

An admin turns search inside files on or off in Settings, Server, General (see [deployment](deployment.md#search-inside-files)). While it is on, new captures go to a dedicated indexing worker. A periodic sweep also picks up
existing uploads, including archived files and photos in albums. Each completed PDF page
or audio chunk becomes searchable. If the worker stops, the next run resumes after the
last saved page or chunk. A file that cannot be decoded stops retrying, and its earlier
matches remain available.

| File | What gets indexed |
| --- | --- |
| PDF | Embedded text by page, with optical character recognition (OCR) for scans and pages that combine a typed header with a scanned image. Page numbers start at 1 and follow the original file order. Up to 200 pages and 64,000 characters per page. |
| Photo | Visible text in the first image frame. OCR reads English and Spanish by default. |
| Recording | A local multilingual Whisper model transcribes up to the first 60 minutes. The start and end times are estimates from speech recognition. |
| Plain text | UTF-8 files the text viewer can open, including JSON, XML and YAML, up to 512 KiB. |

A file-content match requires all query words in one passage. The palette offers up to
five locations per item or album. Each upload contributes at most two million extracted
characters or 5,000 passages. Files that produce no text remain findable by name.
The extractor image includes the OCR languages and speech model. Files are processed locally.

## Order

Items matching more words of the query (of three letters or more) come first. Among those matching as many, title
matches come first, then matches on the URL and the link or file details, then the body.
Typos rank below words matched as written, and items that only match through typos (without
every word or a close meaning) come after all the others: a similar word alone is a weak
guess, like `paris` for "para". Closeness in meaning counts more the longer the query: a
single word goes mostly by its matches, a sentence mostly by what it means, but items with
every word still come first. Ties go to the newest item. The palette shows the
best 20 items, under up to five boards and five collections.

## Opening a result

↑ ↓ move, Enter opens. Boards and collections open their page. Items open in the
[viewer](viewer.md), where ← → go through the other results; ⌘Enter (Ctrl+Enter) opens a note
in the editor instead. Esc or ⌘K closes the palette.

The capture box keeps `/` to focus it; ⌘K used to focus it too.

## Related items

Under a note, *Related* lists up to five other items close in meaning to it, archived ones
included, each with the passage that makes it related. A note opens in the editor, anything
else in the viewer. The list is hidden when nothing is close enough, and without the
embedder.

It follows what the note said when its chunks were last made, about a minute after an edit,
and checks again every minute while the note is open.

## How it works

Each item has two columns that Postgres generates and keeps up to date on every save
(`apps/items/search.py`):

- `search_text`: the title, URL, preview and file details and body, lowercased and without
  accents, with a trigram index (`pg_trgm`). Matching runs on it: a substring match per word,
  or trigram word similarity (threshold 0.5) for a typo. An item matches with every word, or
  with any word of three letters or more.
- `search_vector`: the same text as a weighted `tsvector` (title A, details B, body C) with the
  `simple` configuration, so Spanish and English words are both kept as written. Ranking uses
  it: `ts_rank` on word prefixes, plus a small share of the trigram similarity. The `rank`
  of a result is the number of words it matches plus that relevance, squeezed below 1.

### Indexing uploads

A dedicated worker with one slot handles the `file-index` queue. The scheduler checks for older uploads every 15 seconds and processes up to 32 eligible
files per sweep. After 2 minutes it yields at the next page or audio chunk, so a new upload waits at most
about that long behind a long file. Newly
captured files receive their own task once the upload commits. Failed dispatches are
covered by the sweep. Replacing a file resets its progress.

The sweep is queued by the ordinary worker only while search inside files is on, so nothing piles
up in Redis while it is off. The indexer container runs `apps/items/indexer_gate.py`, which reads
the switch from Postgres every 30 seconds without loading Django, starts the `file-index` worker
when it is on and gives it a warm shutdown when it is turned off. Turned off, the sweep in progress
also stops after the current file. While it is off, passages stay in the database but are left out
of search.

An unavailable extractor leaves files eligible for retry after five minutes. A file-specific processing failure is also retried after five minutes. After three unsuccessful
attempts at the same position the worker stops. Fixing a missing media tool or model
can make those files readable. To retry them from their saved positions, run this in
`python manage.py shell` on the server.

```python
from django.utils import timezone
from apps.items.models import FileIndex

FileIndex.objects.filter(retry_at__isnull=True, attempts__gt=0).update(
    retry_at=timezone.now(), attempts=0
)
```

### Choosing a transcription model

The extractor defaults to multilingual Whisper **tiny** (74 MiB). Multilingual **base** (141 MiB) recovered more Spanish and English search terms in a small CPU comparison and used about 47% more CPU time overall. If finding keywords matters more than indexing speed, mount the base model in the extractor and set `WHISPER_MODEL` to its path.

| Recordings | Model | Keywords found | Word errors / reference words | Wall time | CPU time |
| --- | --- | ---: | ---: | ---: | ---: |
| Spanish, 47.7 s | tiny | 21/28 | 48/99 | 4.2 s | 8.0 s |
| Spanish, 47.7 s | base | 23/28 | 37/99 | 5.7 s | 11.1 s |
| English, 45.0 s | tiny | 8/11 | 55/81 | 3.6 s | 7.0 s |
| English, 45.0 s | base | 9/11 | 47/81 | 5.6 s | 10.9 s |

The comparison used four telephone recordings per language, rows 0–3 of the `es-ES` and `en-US` train splits, resampled to 16 kHz mono. On an Apple M4 Pro, whisper.cpp v1.8.3 ran each clip in a fresh process with two CPU threads and `-ng -l auto -ml 1 -sow -oj`. Times include model loading and are the median of three passes. Each distinct reference word of six or more characters counted as a keyword once per clip. Matching ignores case, punctuation and accents. These clips cover 3–24 seconds each. Longer recordings, code-switching and Umbrel hardware can give different results. [PolyAI MINDS-14 recordings and references (CC BY 4.0)](https://huggingface.co/datasets/PolyAI/minds14/tree/40ce77cb32a384e4d50a568e1ec39ac804019d33)

Language detection runs independently for each 60-second chunk. For predominantly Spanish recordings, set `WHISPER_LANGUAGE=es` to use Spanish consistently. Leave it at `auto` for multilingual libraries.

### Meaning

The `embedder` container (`docker/embedder`) runs `paraphrase-multilingual-MiniLM-L12-v2` with
fastembed (ONNX, CPU only, no PyTorch). The model is built into its image: nothing leaves the
server. It reads about 128 tokens, so each item's text (title, link or file details, body
without URLs) is cut into chunks of up to 400 characters, each starting with the title, and
stored with its 384-number vector in `ItemChunk` (`pgvector`; `apps/items/embeddings.py`).

- **Keeping up:** every minute the worker embeds the items whose `search_text` changed since
  their chunks were made (an MD5 kept in `Item.embedded_hash`), newest first, for up to 45
  seconds. That covers edits, link previews, imports and items from before semantic search,
  with nothing to call on save.
- **Searching:** the query's vector is asked for while searching (a few milliseconds; at most
  2 seconds before giving up). Items whose closest chunk has a cosine similarity of 0.35 or
  more match, up to 50. Their closeness (0 at the threshold, 1 identical) is added to the
  rank, weighted by the number of words of three letters or more in the query, minus a half.
- **No index on the vectors:** each search compares against every chunk of the user's
  items, which takes milliseconds at a personal scale. An HNSW index would drop matches
  filtered out after the index lookup.
- **Related items:** a note's first 16 chunks are compared with every chunk of the user's
  other items, using the vectors already stored: nothing is sent to the embedder. Each item
  counts by its closest chunk, with the same 0.35 threshold as search, and that chunk
  (without its title) is the passage shown. Sample content and album images are left out
  (`apps/items/related.py`).
- **Without the embedder** (`EMBEDDER_URL` empty, or the container down) search goes by
  words alone, and items wait to be embedded until it is back.
- **Changing the model** means new vectors for everything: a migration that empties
  `ItemChunk` and `embedded_hash` (and changes the dimensions if they differ).

Accents are removed by `brain_unaccent()`, an immutable wrapper around `unaccent()` created by
the migration, since generated columns only accept immutable functions. Default querysets
leave both columns out (`ItemManager`): only searches read them.

## API

| Method | Path | |
| --- | --- | --- |
| `GET` | `/api/items/search/?q=<text>` | The best 20 matches as `[{"item", "album_image", "matches"}]`, archived included. `album_image` is the id of the image that matched when `item` is an album, else `null`. |
| `GET` | `/api/items/<id>/related/` | Up to five items close in meaning to `<id>`, closest first, as `[{"item", "passage"}]`, archived included. Empty without the embedder or until the item's text has been embedded. |
| `GET` | `/api/items/?q=<text>` | The usual list (album images left out, other filters apply), with the same matching, sorted by relevance. The board's *Add items* panel uses it. |

Each entry in `matches` contains a short `text` excerpt, `page`, `start_seconds` and
`end_seconds`. Locations that do not apply are `null`. For an album hit,
`matches[].album_image` identifies the specific photo. Metadata-only results have an
empty `matches` list.
