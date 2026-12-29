"""
A blog's icon: what the browser tab, bookmarks and a phone's home screen show
for it. The browser crops and shrinks it before uploading, so re-encoding it
here stays cheap; the limits below keep it that way.

PNG, not WebP like the blog's other images: it keeps transparency, and it is
the one format every browser and phone reads as an icon (iOS's home screen
reads no other).
"""

import io
import logging

from PIL import Image, ImageOps

from apps.items.collection_images import FORMATS, MAX_BYTES, MAX_PIXELS

logger = logging.getLogger(__name__)

# What a phone's home screen asks for; browsers shrink it for the tab.
SIZE = 180


def make_site_icon(file):
    """PNG bytes of `file` cropped square at SIZE, or None if unusable."""
    if file.size > MAX_BYTES:
        return None
    try:
        with Image.open(file, formats=FORMATS) as image:
            width, height = image.size
            if width * height > MAX_PIXELS:
                return None
            image = ImageOps.exif_transpose(image).convert("RGBA")
            square = ImageOps.fit(image, (SIZE, SIZE))
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        logger.info("Unusable site icon: %s", exc)
        return None
    output = io.BytesIO()
    square.save(output, format="PNG", optimize=True)
    return output.getvalue()
