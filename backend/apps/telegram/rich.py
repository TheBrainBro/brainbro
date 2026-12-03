"""
Rich messages (https://core.telegram.org/bots/api#richmessage) as Markdown, in
the notes' dialect. Telegram sends these, with headings, lists or tables, as
blocks in `rich_message`, without any `text`.
"""

import re

# Inline text that the notes would read as formatting.
INLINE = re.compile(r"[\\`*~^]|(?<!\w)_|_(?!\w)")
# The same at the start of a line: headings, quotes, lists, rules.
LINE_START = re.compile(r"^(?=#{1,6}(?:\s|$)|>|[-+:](?:\s|$)|:::|=+$|-[\s-]*$)")
NUMBERED = re.compile(r"^(\d{1,9})(?=[.)](?:\s|$))")

MARKS = {
    "bold": "**",
    "italic": "*",
    "strikethrough": "~~",
    "underline": "++",
    "marked": "==",
    "subscript": "~",
    "superscript": "^",
}
# Blocks that carry a file, other than photos.
FILES = ("animation", "audio", "document", "video", "voice_note")


def rich_markdown(message, save_photo):
    """
    The Markdown of a `RichMessage`. `save_photo` stores a photo, given its
    sizes, and returns the `src` a note shows it by.
    """
    return _blocks(message.get("blocks"), save_photo)


def _blocks(blocks, save_photo):
    parts = (_block(block, save_photo) for block in blocks or [])
    return "\n\n".join(part for part in parts if part.strip())


def _block(block, save_photo):
    write = BLOCKS.get(block.get("type"), _content)
    return write(block, save_photo)


def _heading(block, save_photo):
    text = _one_line(block.get("text"))
    return f"{'#' * block.get('size', 1)} {text}" if text else ""


def _quote(block, save_photo):
    quote = _join(
        _paragraph(block.get("text")),
        _blocks(block.get("blocks"), save_photo),
        _paragraph(block.get("credit")),
    )
    return "\n".join(f"> {line}" if line else ">" for line in quote.split("\n"))


def _details(block, save_photo):
    return _join(
        _wrap(_one_line(block.get("summary")), "**"),
        _blocks(block.get("blocks"), save_photo),
    )


def _content(block, save_photo):
    """Text, media or a group of media, with a caption or not."""
    kind = block.get("type")
    content = _paragraph(block.get("text"))
    if kind == "photo" and block.get("photo"):
        content = f"![]({save_photo(block['photo'])})"
    elif kind == "map":
        place = block.get("location", {})
        content = f"{place.get('latitude')}, {place.get('longitude')}"
    elif kind in FILES:
        name = (block.get(kind) or {}).get("file_name") or kind.replace("_", " ")
        content = f"{_escape(name)} (file left on Telegram)"
    caption = block.get("caption") or {}
    return _join(
        content,
        _blocks(block.get("blocks"), save_photo),
        _paragraph(caption.get("text")),
        _paragraph(caption.get("credit")),
    )


def _join(*parts):
    return "\n\n".join(part for part in parts if part)


def _list(block, save_photo):
    lines = []
    for item in block.get("items", []):
        # Only numbers are list markers in Markdown: "a." counts by its value.
        marker = f"{item['value']}." if "value" in item else "-"
        text = _blocks(item.get("blocks"), save_photo)
        if item.get("has_checkbox"):
            text = f"[{'x' if item.get('is_checked') else ' '}] {text}"
        indent = " " * (len(marker) + 1)
        first, *rest = text.split("\n")
        lines.append(f"{marker} {first}")
        lines.extend(indent + line if line else "" for line in rest)
    return "\n".join(lines)


def _table(block, save_photo):
    rows = block.get("cells", [])
    # Markdown has no spans: the cells one covers are left empty.
    grid = {}
    for y, row in enumerate(rows):
        x = 0
        for cell in row:
            while (y, x) in grid:
                x += 1
            for down in range(cell.get("rowspan", 1)):
                for right in range(cell.get("colspan", 1)):
                    grid[y + down, x + right] = ""
            grid[y, x] = _one_line(cell.get("text")).replace("|", r"\|")
    if not grid:
        return ""
    width = max(x for _, x in grid) + 1
    lines = [
        "| " + " | ".join(grid.get((y, x), "") for x in range(width)) + " |"
        for y in range(len(rows))
    ]
    lines.insert(1, "|" + " --- |" * width)
    return _join("\n".join(lines), _paragraph(block.get("caption")))


def _fenced(text, language):
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def _paragraph(text):
    """Inline text as a block: its line breaks kept, its lines never markup."""
    lines = []
    for line in _inline(text).strip().split("\n"):
        line = LINE_START.sub(r"\\", line.strip(), count=1) if line.strip() else ""
        lines.append(
            NUMBERED.sub(r"\1\\", line, count=1) if line[:1].isdigit() else line
        )
    result = lines[0]
    for before, line in zip(lines, lines[1:], strict=False):
        # Two spaces: a line break the notes show.
        result += ("  \n" if before and line else "\n") + line
    return result


def _one_line(text):
    return " ".join(_inline(text).split())


def _inline(text):
    """A `RichText` (a string, a list of them or an object) as Markdown."""
    if not text:
        return ""
    if isinstance(text, str):
        return _escape(text)
    if isinstance(text, list):
        return "".join(map(_inline, text))
    kind, inner = text.get("type"), text.get("text")
    if kind in MARKS:
        return _wrap(_inline(inner), MARKS[kind])
    if kind == "code":
        return _code(_plain(inner))
    if kind == "mathematical_expression":
        return _code(text.get("expression", ""))
    if kind == "url":
        return _link(inner, text.get("url", ""))
    if kind == "button":
        return _button(text.get("button", {}))
    if kind == "custom_emoji":
        return text.get("alternative_text", "")
    return _inline(inner)


def _plain(text):
    """A `RichText` without any formatting."""
    if not text:
        return ""
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        return "".join(map(_plain, text))
    return (
        _plain(text.get("text"))
        or text.get("alternative_text")
        or text.get("expression")
        or ""
    )


def _escape(text):
    return INLINE.sub(r"\\\g<0>", text)


def _wrap(text, mark):
    """`text` between marks, line by line and without the spaces around it."""
    return re.sub(r"\S(?:.*\S)?", lambda match: f"{mark}{match[0]}{mark}", text)


def _code(text):
    def span(match):
        code = match[0]
        if "`" not in code:
            return f"`{code}`"
        fence = "`" * (max(map(len, re.findall("`+", code))) + 1)
        return f"{fence} {code} {fence}"

    return re.sub(r"\S(?:.*\S)?", span, text)


def _link(text, url):
    # An address written as such stays bare, so one alone becomes a link item.
    if _plain(text).strip() == url:
        return url
    label = _one_line(text).replace("[", r"\[").replace("]", r"\]")
    return f"[{label}](<{url}>)" if re.search(r"[ ()]", url) else f"[{label}]({url})"


def _button(button):
    """Only buttons that open an address mean something outside Telegram."""
    return _link(button.get("text"), button["url"]) if button.get("url") else ""


# Blocks with Markdown of their own; the rest are `_content`.
BLOCKS = {
    "heading": _heading,
    "pre": lambda block, _: _fenced(
        _plain(block.get("text")), block.get("language", "")
    ),
    "mathematical_expression": lambda block, _: _fenced(
        block.get("expression", ""), "latex"
    ),
    "divider": lambda block, _: "---",
    "list": _list,
    "table": _table,
    "buttons": lambda block, _: " ".join(
        filter(None, map(_button, block.get("buttons", [])))
    ),
    "blockquote": _quote,
    "expandable_blockquote": _quote,
    "pullquote": _quote,
    "details": _details,
}
