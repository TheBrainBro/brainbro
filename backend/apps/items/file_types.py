"""Media formats shared by capture and the standalone extractor."""

PDF_TYPE = "application/pdf"
MAX_IMAGE_PIXELS = 50_000_000

# Detected MIME type -> (Pillow format, stored extension).
IMAGE_TYPES = {
    "image/jpeg": ("JPEG", "jpg"),
    "image/png": ("PNG", "png"),
    "image/gif": ("GIF", "gif"),
    "image/webp": ("WEBP", "webp"),
    "image/avif": ("AVIF", "avif"),
    "image/heic": ("HEIF", "heic"),
    "image/heif": ("HEIF", "heif"),
}
