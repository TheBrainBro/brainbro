"""File search limits and records shared across the internal HTTP interface."""

from dataclasses import dataclass, field

from .audio import AUDIO_TYPES
from .file_types import IMAGE_TYPES, PDF_TYPE

# Match the text viewer's formats and size limit.
TEXT_TYPES = {
    "application/json",
    "application/xml",
    "application/yaml",
    "application/x-yaml",
    "application/javascript",
    "application/x-sh",
}
SUPPORTED_MIMES = frozenset({PDF_TYPE, *IMAGE_TYPES, *AUDIO_TYPES, *TEXT_TYPES})
MAX_TEXT_CHARS = 2_000_000
MAX_PASSAGES = 5000


@dataclass
class Passage:
    text: str
    page: int | None = None
    start_seconds: float | None = None
    end_seconds: float | None = None
    words: list[dict] = field(default_factory=list)


@dataclass
class Batch:
    next_cursor: int
    passages: list[Passage]


class UnreadableFile(Exception):
    """The stored bytes cannot be processed, including password-protected PDFs."""


def supports(mime: str) -> bool:
    return mime in SUPPORTED_MIMES or mime.startswith("text/")
