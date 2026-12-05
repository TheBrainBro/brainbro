"""Stream checkpointed passages from the optional private extractor."""

import http.client
import json
import os
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings

from .extraction_types import (
    MAX_PASSAGES,
    MAX_TEXT_CHARS,
    SUPPORTED_MIMES,
    Batch,
    Passage,
    UnreadableFile,
    supports,
)

__all__ = [
    "MAX_PASSAGES",
    "MAX_TEXT_CHARS",
    "SUPPORTED_MIMES",
    "Batch",
    "ExtractorUnavailable",
    "Passage",
    "UnreadableFile",
    "extract_batches",
    "supports",
]

# Includes an entire viewer-sized text file, even if every character is escaped.
MAX_RECORD = 4 * 1024 * 1024


class ExtractorUnavailable(Exception):
    """No service to answer this request. Keep the file eligible for indexing."""


def extract_batches(path: Path, mime: str, cursor: int = 0):
    if not settings.EXTRACTOR_URL:
        raise ExtractorUnavailable("No extractor configured")
    url = urlsplit(settings.EXTRACTOR_URL)
    client = {"http": http.client.HTTPConnection, "https": http.client.HTTPSConnection}
    endpoint = url.path.rstrip("/") + "/extract"
    with (
        path.open("rb") as source,
        closing(client[url.scheme](url.hostname, url.port, timeout=3)) as conn,
    ):
        headers = {
            "Content-Type": mime,
            "Content-Length": str(os.fstat(source.fileno()).st_size),
            "X-Extraction-Cursor": str(cursor),
        }
        try:
            conn.connect()
            conn.sock.settimeout(16 * 60 + 5)
            conn.request("POST", endpoint, source, headers)
            with conn.getresponse() as response:
                if response.status in (413, 415):
                    raise UnreadableFile(
                        f"Extractor rejected input ({response.status})"
                    )
                if response.status != 200:
                    raise ExtractorUnavailable(f"Extractor HTTP {response.status}")
                yield from _read_batches(response, cursor)
        except (http.client.HTTPException, OSError) as exc:
            raise ExtractorUnavailable("Extractor connection interrupted") from exc


def _read_batches(response, cursor):
    while True:
        line = response.readline(MAX_RECORD + 1)
        if len(line) > MAX_RECORD:
            raise ValueError("Oversized extraction record")
        if not line.endswith(b"\n"):
            raise ExtractorUnavailable("Incomplete extractor response")
        record = json.loads(line)
        if record == {"done": True}:
            return
        if record == {"error": "unreadable"}:
            raise UnreadableFile("Extractor could not read this file")
        if record == {"error": "failed"}:
            raise RuntimeError("File extraction failed")
        next_cursor = record["next_cursor"]
        if type(next_cursor) is not int or next_cursor <= cursor:
            raise ValueError("Invalid extraction cursor")
        cursor = next_cursor
        yield Batch(cursor, [Passage(**p) for p in record["passages"]])
