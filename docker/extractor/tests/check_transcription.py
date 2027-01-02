"""Transcribe the fixtures with the extractor image's own tools, end to end.

CI runs it inside the built image (ffmpeg decodes, TinyASR transcribes):

    docker run --rm -v "$PWD/docker/extractor/tests:/tests:ro" brainbro-extractor:ci \
        python /tests/check_transcription.py

The clips are from Google FLEURS (see README.md). Each must give passages with
times, in order, and most of the expected words.
"""

import sys
import unicodedata
from pathlib import Path

from engine import extract_batches

FIXTURES = Path(__file__).parent
EXPECTED = {
    "fleurs-es.ogg": "recomienda enfáticamente viajeros informen riesgo extremo "
    "visitan afectar planes viaje",
    "fleurs-en.ogg": "however slow communication channels styles west lag behind",
}


def words(text):
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return {w.strip(".,;:!?¿¡'\"") for w in text.split()}


failed = False
for name, expected in EXPECTED.items():
    passages = [
        passage
        for batch in extract_batches(FIXTURES / name, "audio/ogg")
        for passage in batch.passages
    ]
    heard = words(" ".join(passage.text for passage in passages))
    missing = words(expected) - heard
    timed = all(
        0 <= passage.start_seconds <= passage.end_seconds and passage.words
        for passage in passages
    )
    ok = passages and timed and len(missing) <= 1
    failed |= not ok
    print(f"{'ok' if ok else 'FAILED'} {name}: {' / '.join(p.text for p in passages)}")
    if missing:
        print(f"  missing: {', '.join(sorted(missing))}")
sys.exit(1 if failed else 0)
