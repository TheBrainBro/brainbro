"""
A published note's social card: the image its shared link shows when the
note has no image of its own. Its title on the app's off-white, with the
blog's (or author's) name and photo under it, drawn with Pillow.

The fonts are the app's own (`fonts/`, OFL). Fredoka draws Latin and Hebrew,
Nunito Latin, Cyrillic and Vietnamese; characters neither has (emoji, CJK)
are left out. A title with nothing left to draw gets no card, and neither
does a right-to-left one when Pillow can't lay it out (it needs raqm), so
it isn't drawn backwards.

A drawn card is kept in the cache by its version, which changes with what
it shows, so it is drawn once and not on every request.
"""

import functools
import io
import logging
import unicodedata
from pathlib import Path

from django.core.cache import cache
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, features
from redis.exceptions import RedisError

from apps.items.collection_images import FORMATS, MAX_PIXELS

from .social_images import SIZE

logger = logging.getLogger(__name__)

# Change it when the card's look changes, so shared links pick up the new one.
DESIGN_VERSION = "3"

FONTS = Path(__file__).parent / "fonts"
TITLE_FONTS = ("Fredoka.ttf", "Nunito.ttf")
LABEL_FONT = "Nunito.ttf"
# How long a drawn card stays in the cache. Its key changes with what it
# shows, so this only bounds how long an unused one takes room.
CACHE_TIMEOUT = 7 * 24 * 60 * 60
CACHE_PREFIX = "social-card"
RIGHT_TO_LEFT = ("R", "AL")
# A character no font has: what a font draws for one it lacks.
MISSING = "\U000f0000"

MARGIN = 80
TITLE_SIZES = (76, 68, 60, 54)
MAX_LINES = 4
LINE_SPACING = 1.18
PICTURE = 72
LABEL_SIZE = 34
LABEL_GAP = 22
TITLE_GAP = 48

# The app's colors: its off-white and near-black (`--color-zinc-50`, `-950`),
# a mid gray (`-600`), and the accent (`--color-accent-*`) for the letter.
BACKGROUND = "#fbf8f3"
TEXT = "#141218"
LABEL_TEXT = "#52525b"
LETTER_BACKGROUND = ("#9b80e0", "#6339c4")
LETTER_TEXT = "#ffffff"


@functools.cache
def font(name, size, weight):
    face = ImageFont.truetype(FONTS / name, size)
    face.set_variation_by_name(weight)
    return face


@functools.cache
def has_glyph(name, char):
    """Whether the font `name` draws `char` (and not its missing-glyph box)."""
    face = font(name, 40, "Regular")

    def drawn(text):
        image = Image.new("L", (80, 80))
        ImageDraw.Draw(image).text((10, 10), text, font=face, fill=255)
        return image.tobytes()

    return drawn(char) != drawn(MISSING)


def drawable(name, char):
    return char.isspace() or has_glyph(name, char)


@functools.cache
def lays_out_right_to_left():
    """Whether Pillow can order right-to-left text (it needs libraqm)."""
    return features.check("raqm")


def right_to_left(text):
    return any(unicodedata.bidirectional(char) in RIGHT_TO_LEFT for char in text)


def title_text(title):
    """
    `(font, text)`: the title as the card draws it, without what no font
    has, in the first font that has all the rest. The text is "" when
    nothing is left to draw, or when it is right-to-left and Pillow would
    draw it backwards.
    """
    text = unicodedata.normalize("NFC", title)
    if right_to_left(text) and not lays_out_right_to_left():
        return TITLE_FONTS[0], ""
    kept = "".join(
        char
        for char in text
        if unicodedata.category(char)[0] != "C"
        and any(drawable(name, char) for name in TITLE_FONTS)
    )
    kept = " ".join(kept.split())
    name = next(
        (n for n in TITLE_FONTS if all(drawable(n, char) for char in kept)),
        TITLE_FONTS[-1],
    )
    return name, "".join(char for char in kept if drawable(name, char))


def label_text(label):
    """
    The name under the title as the card draws it, or "" for a right-to-left
    one Pillow would draw backwards: the photo shows on its own.
    """
    text = " ".join(unicodedata.normalize("NFC", label).split())
    if right_to_left(text) and not lays_out_right_to_left():
        return ""
    return " ".join("".join(c for c in text if drawable(LABEL_FONT, c)).split())


def longest_fit(text, face, width, low=0, suffix=""):
    """
    The most characters of `text` (at least `low`) whose start, with
    `suffix`, fits in `width`. Searched by halves, so a long word takes a
    few measures and not one per character.
    """
    high = len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if face.getlength(f"{text[:middle]}{suffix}") <= width:
            low = middle
        else:
            high = middle - 1
    return low


def wrap(text, face, width):
    """`text` in lines no wider than `width`; a word too long for one is cut."""
    lines = []
    for word in text.split(" "):
        line = f"{lines[-1]} {word}" if lines else word
        if lines and face.getlength(line) <= width:
            lines[-1] = line
            continue
        while face.getlength(word) > width:
            cut = longest_fit(word[: len(word) - 1], face, width, low=1)
            lines.append(word[:cut])
            word = word[cut:]
        lines.append(word)
    return lines


def shorten(line, face, width):
    """`line` with an ellipsis at its end, cut (between words if it can) to fit."""
    line = line[: longest_fit(line, face, width, suffix="…")]
    if " " in line.strip():
        line = line.rstrip().rsplit(" ", 1)[0]
    return f"{line.rstrip(' .,;:')}…"


def fit_title(name, text, width):
    """`(face, lines)` for the title: the largest size that fits, or else cut."""
    for size in TITLE_SIZES:
        face = font(name, size, "SemiBold")
        lines = wrap(text, face, width)
        if len(lines) <= MAX_LINES:
            return face, lines
    kept = lines[:MAX_LINES]
    kept[-1] = shorten(f"{kept[-1]} {lines[MAX_LINES]}", face, width)
    return face, kept


def gradient(size, colors):
    """A diagonal gradient between two colors, top left to bottom right."""
    down = Image.linear_gradient("L").resize(size)
    across = Image.linear_gradient("L").rotate(90).resize(size)
    return ImageOps.colorize(ImageChops.add(down, across, scale=2), *colors)


def circle_mask(size):
    scale = 4  # Drawn larger and shrunk, so the edge is smooth.
    mask = Image.new("L", (size * scale, size * scale))
    ImageDraw.Draw(mask).ellipse((0, 0, size * scale, size * scale), fill=255)
    return mask.resize((size, size), Image.Resampling.LANCZOS)


def picture_image(file):
    """The photo in `file`, square at PICTURE, or None if unusable."""
    try:
        with file.open("rb"), Image.open(file, formats=FORMATS) as image:
            width, height = image.size
            if width * height > MAX_PIXELS:
                return None
            image = ImageOps.exif_transpose(image).convert("RGB")
            return ImageOps.fit(image, (PICTURE, PICTURE))
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        logger.info("Unusable picture for a social card: %s", exc)
        return None


def letter_image(initial):
    """The placeholder photo: the name's first letter on the accent gradient."""
    image = gradient((PICTURE, PICTURE), LETTER_BACKGROUND)
    letter = initial.upper()
    name = next((n for n in TITLE_FONTS if drawable(n, letter)), None)
    if name and letter.strip():
        face = font(name, PICTURE // 2, "SemiBold")
        ImageDraw.Draw(image).text(
            (PICTURE / 2, PICTURE / 2), letter, font=face, fill=LETTER_TEXT, anchor="mm"
        )
    return image


def render_card(title, label, picture=None, initial=""):
    """
    JPEG bytes of the card for `title`, signed with `label` and the photo in
    the file `picture` (or else `initial` as a placeholder), or None when
    the title has nothing to draw.
    """
    name, text = title_text(title)
    if not text:
        return None
    width, height = SIZE
    card = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(card)

    footer_top = height - MARGIN - PICTURE
    photo = (picture_image(picture) if picture else None) or letter_image(initial)
    card.paste(photo, (MARGIN, footer_top), circle_mask(PICTURE))
    label = label_text(label)
    if label:
        label_face = font(LABEL_FONT, LABEL_SIZE, "Bold")
        label_left = MARGIN + PICTURE + LABEL_GAP
        label = (
            label
            if label_face.getlength(label) <= width - MARGIN - label_left
            else shorten(label, label_face, width - MARGIN - label_left)
        )
        draw.text(
            (label_left, footer_top + PICTURE / 2),
            label,
            font=label_face,
            fill=LABEL_TEXT,
            anchor="lm",
        )

    face, lines = fit_title(name, text, width - 2 * MARGIN)
    line_height = round(face.size * LINE_SPACING)
    block = line_height * len(lines)
    area = footer_top - TITLE_GAP - MARGIN
    top = MARGIN + max(0, (area - block) // 2)
    for number, line in enumerate(lines):
        draw.text(
            (MARGIN, top + number * line_height),
            line,
            font=face,
            fill=TEXT,
            anchor="la",
        )

    output = io.BytesIO()
    card.save(output, format="JPEG", quality=90)
    return output.getvalue()


def card_image(card):
    """
    JPEG bytes of `card` (`pages.SocialCard`), or None when it has nothing
    to draw. Drawn once per version and then read from the cache; while the
    cache doesn't answer, drawn every time.
    """
    key = f"{CACHE_PREFIX}:{card.version}"
    try:
        image = cache.get(key)
    except RedisError as exc:
        logger.warning("Social card cache unavailable: %s", exc)
        return render_card(card.title, card.label, card.picture, card.initial)
    if image is None:
        image = render_card(card.title, card.label, card.picture, card.initial)
        if image:
            try:
                cache.set(key, image, CACHE_TIMEOUT)
            except RedisError as exc:
                logger.warning("Social card cache unavailable: %s", exc)
    return image
