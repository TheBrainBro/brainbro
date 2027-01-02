"""Internal file-in, passages-out service. Only one extraction runs at a time."""

import json
import os
import selectors
import signal
import subprocess
import sys
import threading
from contextlib import suppress
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import monotonic

from apps.items.extraction_types import UnreadableFile, supports

MAX_UPLOAD = int(os.environ.get("UPLOAD_MAX_SIZE", 50 * 1024 * 1024))
SLOT = threading.Lock()


def extract(path, mime, cursor):
    from engine import extract_batches

    try:
        for batch in extract_batches(Path(path), mime, cursor):
            print(json.dumps(asdict(batch), ensure_ascii=False))
    except UnreadableFile:
        return 2
    return 0


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

    def do_POST(self):
        if self.path != "/extract":
            return self.send_error(404)
        mime = self.headers.get("Content-Type", "")
        if not supports(mime):
            return self.send_error(415)
        try:
            length = int(self.headers["Content-Length"])
            cursor = int(self.headers.get("X-Extraction-Cursor", 0))
            if length < 0 or cursor < 0 or self.headers.get("Transfer-Encoding"):
                raise ValueError
        except (ValueError, TypeError):
            return self.send_error(400)
        if length > MAX_UPLOAD:
            return self.send_error(413)
        if not SLOT.acquire(blocking=False):
            return self.send_error(503)
        try:
            with NamedTemporaryFile() as source:
                self.receive(source, length)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                final = self.stream(source.name, mime, cursor)
        except EOFError:
            return self.send_error(400)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        finally:
            SLOT.release()
        with suppress(BrokenPipeError, ConnectionResetError):
            self.wfile.write(final or b"")

    def receive(self, source, length):
        while length:
            chunk = self.rfile.read(min(length, 64 * 1024))
            if not chunk:
                raise EOFError
            source.write(chunk)
            length -= len(chunk)
        source.flush()

    def stream(self, path, mime, cursor):
        # Run native parsers in a process group so a disconnected worker (or an
        # expired deadline) also stops its in-flight OCR, decoder and speech
        # recognizer.
        # nosemgrep: dangerous-subprocess-use-audit -- fixed command, request on stdin
        with subprocess.Popen(
            [sys.executable, "-u", __file__, "extract"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            start_new_session=True,
        ) as child:
            try:
                with child.stdin:
                    child.stdin.write(json.dumps([path, mime, cursor]).encode())
                with selectors.DefaultSelector() as selector:
                    selector.register(self.connection, selectors.EVENT_READ)
                    selector.register(child.stdout, selectors.EVENT_READ)
                    deadline = monotonic() + 16 * 60
                    while monotonic() < deadline:
                        for key, _ in selector.select(deadline - monotonic()):
                            if key.fileobj is self.connection:
                                return
                            block = child.stdout.read1(64 * 1024)
                            if not block:
                                return {
                                    0: b'{"done":true}\n',
                                    2: b'{"error":"unreadable"}\n',
                                }.get(child.wait(), b'{"error":"failed"}\n')
                            self.wfile.write(block)
                    return b'{"error":"failed"}\n'
            finally:
                if child.returncode is None:
                    os.killpg(child.pid, signal.SIGKILL)

    def log_message(self, fmt, *args):
        if self.path != "/health":
            super().log_message(fmt, *args)


if __name__ == "__main__":
    if sys.argv[1:2] == ["extract"]:
        sys.exit(extract(*json.load(sys.stdin)))
    else:
        ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
