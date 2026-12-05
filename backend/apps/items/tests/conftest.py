import importlib
import os
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from rest_framework.test import APIRequestFactory


@pytest.fixture
def context(user):
    request = APIRequestFactory().get("/")
    request.user = user
    return {"request": request}


@pytest.fixture
def extractor_engine(monkeypatch):
    backend = Path(__file__).resolve().parents[3]
    monkeypatch.syspath_prepend(str(backend.parent / "docker" / "extractor"))
    return importlib.import_module("engine")


@pytest.fixture
def extractor_server(extractor_engine, monkeypatch, settings):
    backend = Path(__file__).resolve().parents[3]
    monkeypatch.setenv("PYTHONPATH", str(backend), prepend=os.pathsep)
    handler = importlib.import_module("server").Handler
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        settings.EXTRACTOR_URL = f"http://127.0.0.1:{server.server_port}"
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()
