import json
import subprocess
import wave
from time import monotonic
from unittest.mock import patch

import pypdfium2 as pdfium
import pytest
from PIL import Image

from apps.items.extractors import Batch, Passage, UnreadableFile

from .test_uploads import pdf_bytes


def passages(engine, path, mime):
    for batch in engine.extract_batches(path, mime):
        yield from batch.passages


def test_searchable_utf8_text_is_bounded_and_clean(extractor_engine, tmp_path):
    path = tmp_path / "document"
    path.write_bytes(b"\xef\xbb\xbfpurchase\x00 order\r\nreference: 123")
    assert list(passages(extractor_engine, path, "application/json")) == [
        Passage("purchase order\nreference: 123")
    ]
    assert list(passages(extractor_engine, path, "application/zip")) == []
    path.write_bytes(b"x" * (extractor_engine.TEXT_LIMIT + 1))
    assert list(passages(extractor_engine, path, "text/plain")) == []


def test_scanned_pdf_retains_physical_pages_when_a_page_is_blank(
    extractor_engine, tmp_path, monkeypatch
):
    path = tmp_path / "scan.pdf"
    path.write_bytes(pdf_bytes(pages=3))
    recognized = iter(["first", "", "third"])
    monkeypatch.setattr(
        extractor_engine, "_ocr", lambda image, deadline: next(recognized)
    )
    assert list(passages(extractor_engine, path, "application/pdf")) == [
        Passage("first", page=1),
        Passage("third", page=3),
    ]


def test_photo_ocr_extracts_from_pixels_with_bounded_dimensions(
    extractor_engine, tmp_path, monkeypatch
):
    path = tmp_path / "photo"
    Image.new("RGB", (4000, 2000), "navy").save(path, format="PNG")

    def ocr(image, deadline):
        assert max(image.size) == extractor_engine.OCR_SIDE
        assert image.getpixel((4, 4)) == (0, 0, 128)
        return "street sign"

    monkeypatch.setattr(extractor_engine, "_ocr", ocr)
    assert list(passages(extractor_engine, path, "image/png")) == [
        Passage("street sign")
    ]


def fake_tinyasr(words, seen=None):
    def run(command, **kwargs):
        assert command[0] == "tinyasr"
        if seen is not None:
            seen.append(command[command.index("--lang") + 1])
        output = {"lang": "en" if words else None, "words": words}
        return subprocess.CompletedProcess(command, 0, json.dumps(output).encode())

    return run


def test_recognized_words_keep_offsets_in_the_original_recording(
    extractor_engine, tmp_path, monkeypatch
):
    monkeypatch.setenv("TRANSCRIPTION_LANGUAGE", "es")
    languages = []
    words = [
        {"text": "The", "start": 0.5, "end": 1.0, "join": False},
        {"text": "budget.", "start": 1.0, "end": 1.75, "join": False},
        {"text": "Next", "start": 5.6, "end": 6.5, "join": False},
    ]
    monkeypatch.setattr(
        extractor_engine.subprocess, "run", fake_tinyasr(words, languages)
    )
    first, second = extractor_engine._recognize(
        tmp_path / "001.wav", 300, monotonic() + 60
    )
    assert languages == ["es"]
    assert first.text == "The budget."
    assert (first.start_seconds, first.end_seconds) == (300.5, 301.75)
    assert first.words[1] == {"text": "budget.", "start": 301, "end": 301.75}
    assert second.text == "Next"
    assert second.start_seconds == pytest.approx(305.6)


@pytest.mark.parametrize(
    ("environment", "language"),
    [
        ({}, "auto"),
        ({"WHISPER_LANGUAGE": "es"}, "es"),
        ({"WHISPER_LANGUAGE": "es", "TRANSCRIPTION_LANGUAGE": "en"}, "en"),
    ],
)
def test_transcription_language_keeps_the_whisper_setting(
    extractor_engine, tmp_path, monkeypatch, environment, language
):
    monkeypatch.delenv("TRANSCRIPTION_LANGUAGE", raising=False)
    monkeypatch.delenv("WHISPER_LANGUAGE", raising=False)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    languages = []
    monkeypatch.setattr(extractor_engine.subprocess, "run", fake_tinyasr([], languages))
    list(extractor_engine._recognize(tmp_path / "001.wav", 0, monotonic() + 60))
    assert languages == [language]


def test_speech_without_a_model_gives_no_passages(
    extractor_engine, tmp_path, monkeypatch
):
    monkeypatch.setattr(extractor_engine.subprocess, "run", fake_tinyasr([]))
    chunk = tmp_path / "001.wav"
    assert list(extractor_engine._recognize(chunk, 0, monotonic() + 60)) == []


def test_mixed_pdf_indexes_raster_content_and_ignores_a_small_logo(
    extractor_engine, tmp_path, monkeypatch
):
    path = tmp_path / "hybrid.pdf"
    header = "Quarterly inspection report for the public library archive"
    document = pdfium.PdfDocument.new()
    for text, width, height in [
        (header, 400, 100),
        (header, 35, 12),
        ("Inset", 35, 12),
    ]:
        page = document.new_page(500, 650)
        title = pdfium.raw.FPDFPageObj_NewTextObj(document, b"Helvetica", 11)
        chars = (pdfium.raw.FPDF_WCHAR * (len(text) + 1))(*map(ord, text), 0)
        assert pdfium.raw.FPDFText_SetText(title, chars)
        label = pdfium.PdfObject(title)
        label.set_matrix(pdfium.PdfMatrix().translate(10, 500))
        page.insert_obj(label)
        image = pdfium.PdfImage.new(document)
        image.set_bitmap(pdfium.PdfBitmap.from_pil(Image.new("RGB", (10, 10))))
        image.set_matrix(pdfium.PdfMatrix(a=width, d=height, e=10, f=200))
        page.insert_obj(image)
        page.gen_content()
        page.close()
    document.save(path)
    document.close()

    monkeypatch.setattr(
        extractor_engine, "_ocr", lambda image, deadline: "PROJECT ORCHARD"
    )
    assert list(passages(extractor_engine, path, "application/pdf")) == [
        Passage(f"{header}\nPROJECT ORCHARD", page=1),
        Passage(header, page=2),
        Passage("Inset\nPROJECT ORCHARD", page=3),
    ]


def test_resumed_pdf_starts_after_checkpoint_and_advances_past_blank_pages(
    extractor_engine, tmp_path, monkeypatch
):
    path = tmp_path / "scan.pdf"
    path.write_bytes(pdf_bytes(pages=3))
    recognized = iter(["", "  third\x00  "])
    monkeypatch.setattr(
        extractor_engine, "_ocr", lambda image, deadline: next(recognized)
    )
    assert list(
        extractor_engine.extract_batches(path, "application/pdf", cursor=1)
    ) == [
        Batch(2, []),
        Batch(3, [Passage("third", page=3)]),
    ]


def test_audio_resume_decodes_one_interval_and_keeps_the_source_offset(
    extractor_engine, tmp_path, monkeypatch
):
    calls = []

    def decode(command, **kwargs):
        assert command.index("-ss") < command.index("-i")
        calls.append(int(command[command.index("-ss") + 1]))
        duration = int(command[command.index("-t") + 1])
        assert duration == extractor_engine.AUDIO_CHUNK_SECONDS
        with wave.open(command[-1], "wb") as wav:
            wav.setparams(
                (1, 2, extractor_engine.SAMPLE_RATE, 0, "NONE", "not compressed")
            )
            wav.writeframes(bytes(2 * extractor_engine.SAMPLE_RATE))

    def recognize(chunk, offset, deadline):
        yield Passage("story", start_seconds=offset + 0.1, end_seconds=offset + 0.7)

    monkeypatch.setattr(extractor_engine.subprocess, "run", decode)
    monkeypatch.setattr(extractor_engine, "_recognize", recognize)
    batches = list(
        extractor_engine.extract_batches(tmp_path / "voice", "audio/webm", cursor=120)
    )
    assert calls == [120]
    assert batches == [
        Batch(
            extractor_engine.MAX_AUDIO_SECONDS,
            [Passage("story", start_seconds=120.1, end_seconds=120.7)],
        )
    ]
    assert (
        list(
            extractor_engine.extract_batches(
                tmp_path / "voice", "audio/webm", batches[0].next_cursor
            )
        )
        == []
    )
    assert calls == [120]


@pytest.mark.parametrize("mime", ["application/pdf", "text/plain", "image/png"])
def test_permanently_unreadable_files_are_identified(extractor_engine, tmp_path, mime):
    path = tmp_path / "broken"
    path.write_bytes(b"not a valid PDF, image, or UTF-8 document\xff")
    with pytest.raises(UnreadableFile):
        list(extractor_engine.extract_batches(path, mime))


def test_client_round_trip_with_resume(extractor_server, tmp_path):
    from apps.items.extractors import extract_batches

    path = tmp_path / "example"
    path.write_text("a handoff\x00 note")
    with patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launch:
        assert list(extract_batches(path, "text/plain")) == [
            Batch(1, [Passage("a handoff note")])
        ]
        assert list(extract_batches(path, "text/markdown", 1)) == []
    initial, resumed = launch.call_args_list
    assert initial.args == resumed.args
    path.write_bytes(b"\xff")
    with pytest.raises(UnreadableFile):
        list(extract_batches(path, "text/plain"))


def test_service_rejects_invalid_requests(extractor_server, settings, monkeypatch):
    import importlib

    import requests

    url = f"{settings.EXTRACTOR_URL}/extract"
    monkeypatch.setattr(importlib.import_module("server"), "MAX_UPLOAD", 8)
    for headers, data, status in [
        ({"Content-Type": "text/plain", "X-Extraction-Cursor": "-1"}, b"doc", 400),
        ({"Content-Type": "application/zip"}, b"content", 415),
        ({"Content-Type": "text/plain"}, b"excessive", 413),
    ]:
        assert (
            requests.post(url, data=data, headers=headers, timeout=3).status_code
            == status
        )


def test_disconnect_stops_native_job(extractor_server, monkeypatch, tmp_path):
    import importlib
    import sys

    from apps.items.extractors import ExtractorUnavailable, extract_batches

    server = importlib.import_module("server")
    path = tmp_path / "example"
    path.write_text("ok")
    popen = server.subprocess.Popen
    children = []

    def slow_child(command, **options):
        child = popen(
            [
                sys.executable,
                "-u",
                "-c",
                """import time
print('{"next_cursor":1,"passages":[]}')
time.sleep(60)""",
            ],
            **options,
        )
        children.append(child)
        return child

    monkeypatch.setattr(server.subprocess, "Popen", slow_child)
    batches = extract_batches(path, "text/plain")
    assert next(batches) == Batch(1, [])
    with pytest.raises(ExtractorUnavailable, match="503"):
        list(extract_batches(path, "text/plain"))
    batches.close()
    assert children[0].wait(timeout=5) < 0


def test_incomplete_stream_keeps_previous_checkpoint(
    extractor_server, monkeypatch, tmp_path
):
    from apps.items.extractors import ExtractorUnavailable, extract_batches

    def truncated(self, *args):
        self.wfile.write(b'{"next_cursor":1,"passages":[{"text":"saved"}]}\n')

    monkeypatch.setattr(extractor_server.RequestHandlerClass, "stream", truncated)
    path = tmp_path / "example"
    path.write_text("ok")
    batches = extract_batches(path, "text/plain")
    assert next(batches) == Batch(1, [Passage("saved")])
    with pytest.raises(ExtractorUnavailable, match="Incomplete"):
        next(batches)
