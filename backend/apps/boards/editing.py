"""
Changing a board from outside the canvas (the MCP server), one change at a
time, the way the canvas would: put items, sticky notes, groups (frames), pen
lines and edges on it, move, resize and restyle them, and take them off.

Positions here are absolute, on the canvas. The layout keeps them relative to
the group a node or group sits in; `Canvas` converts both ways. Moving a group
takes what it holds along, and taking a group off leaves what it held where it
was, in the group around it, as the canvas does.
"""

import uuid

from .canvas import ITEM_HEIGHT, ITEM_WIDTH, STICKY_SIZE
from .layout import (
    EDGE_ARROWS,
    EDGE_STROKES,
    MAX_LABEL,
    MAX_PEN,
    MAX_SIZE,
    MAX_STICKY_TEXT,
    MAX_STROKE_POINTS,
    MIN_PEN,
    SCHEMA_VERSION,
    LayoutError,
    _choice,
    _color,
    _coordinate,
    _id,
    _number,
    _uuid,
    validate_layout,
)
from .placing import free_spot, view_center

MAX_CHANGES = 500

ADDS = {
    "add_item": "n",
    "add_sticky": "n",
    "add_stroke": "n",
    "add_group": "g",
    "add_edge": "e",
}
OPS = (*ADDS, "update", "remove")

# What `update` may change, by what it changes.
UPDATABLE = {
    "item": {"x", "y", "w", "h", "group"},
    "sticky": {"x", "y", "w", "h", "group", "text", "color"},
    "stroke": {"x", "y", "group", "color", "width"},
    "group": {"x", "y", "w", "h", "group", "title", "color"},
    "edge": {"source", "target", "label", "arrow", "stroke", "color"},
}
# What each add takes, besides `op` and `id`.
ADDABLE = {
    "add_item": {"item_id", "x", "y", "w", "h", "group"},
    "add_sticky": {"text", "color", "x", "y", "w", "h", "group"},
    "add_stroke": {"points", "color", "width", "group"},
    "add_group": {"title", "color", "x", "y", "w", "h", "group"},
    "add_edge": {"source", "target", "label", "arrow", "stroke", "color"},
}


class UnknownItem(LayoutError):
    """An `add_item` for an item that isn't there (or isn't the owner's)."""


class Canvas:
    """
    A layout (current schema) with absolute positions, to change and turn
    back into a layout. `kinds` maps the id of every item that may be on it
    to its kind, for the size of its card.
    """

    def __init__(self, layout, kinds):
        self.kinds = kinds
        self.viewport = layout["viewport"]
        relative = {group["id"]: group for group in layout["groups"]}

        def corner(entry):
            x, y, parent = entry["x"], entry["y"], entry["parent"]
            while parent is not None:
                x, y = x + relative[parent]["x"], y + relative[parent]["y"]
                parent = relative[parent]["parent"]
            return {"x": x, "y": y}

        self.groups = {g["id"]: {**g, **corner(g)} for g in layout["groups"]}
        self.nodes = {n["id"]: {**n, **corner(n)} for n in layout["nodes"]}
        self.edges = {e["id"]: dict(e) for e in layout["edges"]}

    # Reading

    def size(self, node):
        """A node's width and height; its natural ones when it has none."""
        if node["type"] == "sticky":
            natural = STICKY_SIZE, STICKY_SIZE
        elif node["type"] == "item":
            kind = self.kinds.get(node["item"], "note")
            natural = ITEM_WIDTH.get(kind, ITEM_WIDTH["note"]), ITEM_HEIGHT
        else:
            natural = node["w"], node["h"]
        return node["w"] or natural[0], node["h"] or natural[1]

    def boxes(self):
        """Every card's box on the canvas, `(x, y, width, height)`."""
        return [(n["x"], n["y"], *self.size(n)) for n in self.nodes.values()]

    def layout(self):
        """Back to a layout, positions relative to their group, validated."""

        def relative(entry):
            parent = self.groups.get(entry["parent"])
            if parent is None:
                return {**entry, "parent": None}
            return {
                **entry,
                "x": entry["x"] - parent["x"],
                "y": entry["y"] - parent["y"],
            }

        return validate_layout(
            {
                "schema_version": SCHEMA_VERSION,
                "viewport": self.viewport,
                "nodes": [relative(node) for node in self.nodes.values()],
                "groups": [relative(group) for group in self.groups.values()],
                "edges": list(self.edges.values()),
            }
        )

    # Changing

    def apply(self, changes):
        """
        Applies `changes` in order, each on the result of the one before.
        Returns the id each one added or changed. Raises `LayoutError`, with
        the change's path, at the first one that can't be done.
        """
        if not isinstance(changes, list) or not changes:
            raise LayoutError("changes", "Send at least one change.")
        if len(changes) > MAX_CHANGES:
            raise LayoutError("changes", f"At most {MAX_CHANGES} changes per call.")
        ids = []
        for index, change in enumerate(changes):
            path = f"changes[{index}]"
            if not isinstance(change, dict):
                raise LayoutError(path, "Must be an object.")
            op = change.get("op")
            if op not in OPS:
                raise LayoutError(f"{path}.op", f"One of {', '.join(OPS)}.")
            if op in ADDS:
                ids.append(self.add(op, change, path))
            elif op == "update":
                ids.append(self.update(change, path))
            else:
                ids.append(self.remove(change, path))
        return ids

    def add(self, op, change, path):
        allowed = ADDABLE[op] | {"op", "id"}
        self.only(change, allowed, path)
        entry_id = self.new_id(ADDS[op], change.get("id"), f"{path}.id")
        parent = self.parent(change.get("group"), f"{path}.group")
        if op == "add_edge":
            self.edges[entry_id] = {
                "id": entry_id,
                "source": self.end(change.get("source"), f"{path}.source"),
                "target": self.end(change.get("target"), f"{path}.target"),
                **self.edge_looks(change, path, defaults=True),
            }
        elif op == "add_group":
            if any(change.get(name) is None for name in ("x", "y", "w", "h")):
                raise LayoutError(path, "A group needs x, y, w and h.")
            self.groups[entry_id] = {
                "id": entry_id,
                **self.box(change, path, width=None, parent=parent),
                "parent": parent,
                "title": self.text(change.get("title", ""), f"{path}.title", MAX_LABEL),
                "color": _color(change.get("color", ""), f"{path}.color"),
            }
        elif op == "add_stroke":
            self.nodes[entry_id] = {
                "id": entry_id,
                "type": "stroke",
                **self.stroke(change.get("points"), f"{path}.points"),
                "parent": parent,
                "color": _color(change.get("color", ""), f"{path}.color"),
                "width": self.pen(change.get("width", 2), f"{path}.width"),
            }
        elif op == "add_sticky":
            self.nodes[entry_id] = {
                "id": entry_id,
                "type": "sticky",
                **self.box(change, path, width=STICKY_SIZE, parent=parent),
                "parent": parent,
                "text": self.text(
                    change.get("text", ""), f"{path}.text", MAX_STICKY_TEXT
                ),
                "color": _color(change.get("color", ""), f"{path}.color"),
            }
        else:
            item = self.item(change.get("item_id"), f"{path}.item_id")
            width = ITEM_WIDTH.get(self.kinds[item], ITEM_WIDTH["note"])
            self.nodes[entry_id] = {
                "id": entry_id,
                "type": "item",
                **self.box(change, path, width=width, parent=parent),
                "parent": parent,
                "item": item,
            }
        return entry_id

    def update(self, change, path):
        entry_id, entry, what = self.find(change.get("id"), f"{path}.id")
        updatable = UPDATABLE[what]
        self.only(change, updatable | {"op", "id"}, path)
        if len(change) == 2:
            fields = ", ".join(sorted(updatable))
            raise LayoutError(path, f"Nothing to change: send some of {fields}.")
        if what == "edge":
            for end in ("source", "target"):
                if end in change:
                    entry[end] = self.end(change[end], f"{path}.{end}")
            entry.update(self.edge_looks(change, path, defaults=False))
        else:
            self.move(entry_id, entry, what, change, path)
            self.resize(entry, what, change, path)
            self.restyle(entry, change, path)
        return entry_id

    def move(self, entry_id, entry, what, change, path):
        if "group" in change:
            parent = self.parent(change["group"], f"{path}.group")
            inside_itself = parent is not None and entry_id in [
                parent,
                *self.ancestors(parent),
            ]
            if what == "group" and inside_itself:
                raise LayoutError(f"{path}.group", "A group can't go inside itself.")
            entry["parent"] = parent
        if "x" in change or "y" in change:
            x = _coordinate(change.get("x", entry["x"]), f"{path}.x")
            y = _coordinate(change.get("y", entry["y"]), f"{path}.y")
            if what == "group":
                # What it holds goes along.
                dx, dy = x - entry["x"], y - entry["y"]
                for inner in self.inside(entry_id):
                    inner["x"], inner["y"] = inner["x"] + dx, inner["y"] + dy
            entry["x"], entry["y"] = x, y

    def resize(self, entry, what, change, path):
        for dimension in ("w", "h"):
            if dimension not in change:
                continue
            value = change[dimension]
            if value is None and what == "group":
                raise LayoutError(f"{path}.{dimension}", "Groups need a size.")
            entry[dimension] = (
                None
                if value is None
                else _number(value, f"{path}.{dimension}", 1, MAX_SIZE)
            )

    def restyle(self, entry, change, path):
        if "text" in change:
            entry["text"] = self.text(change["text"], f"{path}.text", MAX_STICKY_TEXT)
        if "title" in change:
            entry["title"] = self.text(change["title"], f"{path}.title", MAX_LABEL)
        if "color" in change:
            entry["color"] = _color(change["color"], f"{path}.color")
        if "width" in change:
            entry["width"] = self.pen(change["width"], f"{path}.width")

    def remove(self, change, path):
        self.only(change, {"op", "id"}, path)
        entry_id, entry, what = self.find(change.get("id"), f"{path}.id")
        if what == "edge":
            del self.edges[entry_id]
            return entry_id
        if what == "group":
            # What it held stays where it is, in the group around it.
            for inner in [*self.nodes.values(), *self.groups.values()]:
                if inner["parent"] == entry_id:
                    inner["parent"] = entry["parent"]
            del self.groups[entry_id]
        else:
            del self.nodes[entry_id]
        self.edges = {
            key: edge
            for key, edge in self.edges.items()
            if entry_id not in (edge["source"], edge["target"])
        }
        return entry_id

    # Pieces

    def only(self, change, allowed, path):
        if extra := sorted(set(change) - allowed):
            raise LayoutError(
                path,
                f"{change.get('op')} doesn't take {', '.join(extra)}; it takes "
                f"{', '.join(sorted(allowed - {'op'}))}.",
            )

    def taken(self, entry_id):
        return (
            entry_id in self.nodes or entry_id in self.groups or entry_id in self.edges
        )

    def new_id(self, prefix, given, path):
        if given is None:
            return f"{prefix}-{uuid.uuid4().hex[:12]}"
        entry_id = _id(given, path)
        if self.taken(entry_id):
            raise LayoutError(path, f"Id {entry_id} is taken on this board.")
        return entry_id

    def find(self, entry_id, path):
        for what, entries in (
            ("node", self.nodes),
            ("group", self.groups),
            ("edge", self.edges),
        ):
            if isinstance(entry_id, str) and entry_id in entries:
                entry = entries[entry_id]
                return entry_id, entry, entry["type"] if what == "node" else what
        raise LayoutError(path, f"Nothing with id {entry_id!r} on this board.")

    def parent(self, group_id, path):
        if group_id is None:
            return None
        if not isinstance(group_id, str) or group_id not in self.groups:
            raise LayoutError(path, f"No group with id {group_id!r} on this board.")
        return group_id

    def ancestors(self, group_id):
        found = []
        parent = self.groups[group_id]["parent"]
        while parent is not None:
            found.append(parent)
            parent = self.groups[parent]["parent"]
        return found

    def inside(self, group_id):
        """Every node and group in `group_id`, at any depth."""
        return [
            entry
            for entry in [*self.nodes.values(), *self.groups.values()]
            if entry["parent"] is not None
            and group_id in [entry["parent"], *self.ancestors(entry["parent"])]
        ]

    def end(self, entry_id, path):
        if not isinstance(entry_id, str) or not (
            entry_id in self.nodes or entry_id in self.groups
        ):
            raise LayoutError(
                path, f"No node or group with id {entry_id!r} on this board."
            )
        return entry_id

    def item(self, value, path):
        item_id = _uuid(value, path)
        if item_id not in self.kinds:
            raise UnknownItem(path, f"No item with id {value}.")
        for node in self.nodes.values():
            if node["type"] == "item" and node["item"] == item_id:
                raise LayoutError(
                    path,
                    f"This item is already on the board, as {node['id']}: "
                    "update that one to move it.",
                )
        return item_id

    def box(self, change, path, width, parent):
        """
        Position and size. Without x and y, a card goes in a free spot: in
        the middle of its group, or of the last view.
        """
        if ("x" in change) != ("y" in change):
            raise LayoutError(path, "Send x and y together, or neither.")
        box = {}
        for dimension in ("w", "h"):
            value = change.get(dimension)
            box[dimension] = (
                None
                if value is None
                else _number(value, f"{path}.{dimension}", 1, MAX_SIZE)
            )
        if "x" in change:
            box["x"] = _coordinate(change["x"], f"{path}.x")
            box["y"] = _coordinate(change["y"], f"{path}.y")
            return box
        card = box["w"] or width
        if parent is not None:
            group = self.groups[parent]
            center = {
                "x": group["x"] + group["w"] / 2,
                "y": group["y"] + group["h"] / 2,
            }
        else:
            center = view_center({"viewport": self.viewport})
        x, y = free_spot(center, card, self.boxes())
        box["x"], box["y"] = round(x, 1), round(y, 1)
        return box

    def stroke(self, points, path):
        """A pen line through `points` (absolute): its box and its points in it."""
        if not isinstance(points, list) or not 2 <= len(points) <= MAX_STROKE_POINTS:
            raise LayoutError(path, f"From 2 to {MAX_STROKE_POINTS} [x, y] points.")
        pairs = []
        for i, point in enumerate(points):
            if not isinstance(point, list) or len(point) != 2:
                raise LayoutError(f"{path}[{i}]", "An [x, y] pair.")
            pairs.append([_coordinate(c, f"{path}[{i}]") for c in point])
        left = min(x for x, _ in pairs)
        top = min(y for _, y in pairs)
        width = max(x for x, _ in pairs) - left
        height = max(y for _, y in pairs) - top
        if width > MAX_SIZE or height > MAX_SIZE:
            raise LayoutError(path, f"A line fits in {MAX_SIZE} by {MAX_SIZE}.")
        return {
            "x": left,
            "y": top,
            "w": max(width, 1),
            "h": max(height, 1),
            "points": [[x - left, y - top] for x, y in pairs],
        }

    def edge_looks(self, change, path, defaults):
        looks = {}
        if defaults or "label" in change:
            looks["label"] = self.text(
                change.get("label", ""), f"{path}.label", MAX_LABEL
            )
        for name, choices in (("arrow", EDGE_ARROWS), ("stroke", EDGE_STROKES)):
            if defaults or name in change:
                looks[name] = _choice(change.get(name), f"{path}.{name}", choices)
        if defaults or "color" in change:
            looks["color"] = _color(change.get("color", ""), f"{path}.color")
        return looks

    def text(self, value, path, limit):
        if not isinstance(value, str) or len(value) > limit:
            raise LayoutError(path, f"Text up to {limit} characters.")
        return value

    def pen(self, value, path):
        return _number(value, path, MIN_PEN, MAX_PEN)


def item_ids_added(changes):
    """The item ids the `add_item` changes in `changes` put on a board."""
    if not isinstance(changes, list):
        return set()
    found = set()
    for change in changes:
        if isinstance(change, dict) and change.get("op") == "add_item":
            try:
                found.add(str(uuid.UUID(str(change.get("item_id")))))
            except ValueError:
                pass
    return found
