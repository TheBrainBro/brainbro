"""
The indexer container's main process (`entrypoint indexer`): runs the
`file-index` worker only while search inside files is on.

It reads the switch straight from Postgres every POLL_SECONDS, without
Django, so while it is off the container holds a few MiB instead of a
Celery worker. Turned off, the worker gets a warm shutdown: the page or
audio chunk in progress is saved first. The process itself keeps running,
so the container never exits and any restart policy works.
"""

import os
import signal
import subprocess
import sys
import threading

import psycopg

POLL_SECONDS = 30
WORKER = [
    "celery",
    "-A",
    "config",
    "worker",
    "--queues=file-index",
    "--concurrency=1",
    "--loglevel=info",
]


def switched_on(current):
    """The admin's choice (apps.items.file_search), or `current` if unreadable."""
    try:
        with psycopg.connect(
            host=os.environ.get("POSTGRES_HOST", "localhost"),
            port=os.environ.get("POSTGRES_PORT", "5442"),
            dbname=os.environ.get("POSTGRES_DB", "brain"),
            user=os.environ.get("POSTGRES_USER", "brain"),
            password=os.environ.get("POSTGRES_PASSWORD", "brain"),
            connect_timeout=5,
        ) as conn:
            row = conn.execute(
                "SELECT file_search FROM core_serversettings LIMIT 1"
            ).fetchone()
    except psycopg.Error:
        # Database restarting, or the column not migrated yet: wait and see.
        return current
    # Without a row, the model's default: on.
    return True if row is None else bool(row[0])


def stop_worker(worker):
    worker.send_signal(signal.SIGTERM)
    worker.wait()


def main():
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    worker = None
    on = False
    while not stop.is_set():
        on = switched_on(on)
        if worker is not None and worker.poll() is not None:
            worker = None
        if on and worker is None:
            print("Search inside files is on: starting the indexer.", flush=True)
            # nosemgrep: dangerous-subprocess-use-audit -- fixed command
            worker = subprocess.Popen(WORKER)
        elif not on and worker is not None:
            print("Search inside files is off: stopping the indexer.", flush=True)
            stop_worker(worker)
            worker = None
        stop.wait(POLL_SECONDS)
    if worker is not None and worker.poll() is None:
        stop_worker(worker)
    return 0


if __name__ == "__main__":
    sys.exit(main())
