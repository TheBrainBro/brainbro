import re

import pytest

from apps.boards.editing import Canvas, UnknownItem, item_ids_added
from apps.boards.layout import LayoutError, empty_layout
from apps.boards.placing import overlaps

ITEM = "6b1e2a40-0000-4000-8000-000000000001"


def group(group_id, x, y, parent=None, w=400, h=300):
    return {
        "id": group_id,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "parent": parent,
        "title": "",
        "color": "",
    }


def sticky(node_id, x, y, parent=None):
    return {
        "id": node_id,
        "type": "sticky",
        "x": x,
        "y": y,
        "w": None,
        "h": None,
        "parent": parent,
        "text": "",
        "color": "",
    }


def canvas(nodes=(), groups=(), edges=(), kinds=None):
    layout = {
        **empty_layout(),
        "nodes": list(nodes),
        "groups": list(groups),
        "edges": list(edges),
    }
    return Canvas(layout, kinds or {})


def edited(board, *changes):
    board.apply(list(changes))
    return board.layout()


def test_positions_are_absolute_while_editing():
    board = canvas(
        nodes=[sticky("s", 5, 6, parent="inner")],
        groups=[group("outer", 100, 100), group("inner", 10, 20, parent="outer")],
    )

    assert (board.nodes["s"]["x"], board.nodes["s"]["y"]) == (115, 126)
    assert (board.groups["inner"]["x"], board.groups["inner"]["y"]) == (110, 120)

    layout = edited(board, {"op": "update", "id": "s", "x": 200, "y": 300})

    [node] = layout["nodes"]
    assert (node["x"], node["y"], node["parent"]) == (90, 180, "inner")


def test_moving_a_group_takes_what_it_holds_along():
    board = canvas(
        nodes=[sticky("s", 5, 6, parent="inner"), sticky("out", 0, 0)],
        groups=[group("outer", 100, 100), group("inner", 10, 20, parent="outer")],
    )

    board.apply([{"op": "update", "id": "outer", "x": 200, "y": 100}])

    assert board.nodes["s"]["x"] == 215
    assert board.groups["inner"]["x"] == 210
    assert board.nodes["out"]["x"] == 0


def test_a_card_put_in_a_group_keeps_its_place():
    board = canvas(nodes=[sticky("s", 500, 500)], groups=[group("g", 400, 400)])

    layout = edited(board, {"op": "update", "id": "s", "group": "g"})

    [node] = layout["nodes"]
    assert (node["x"], node["y"], node["parent"]) == (100, 100, "g")


def test_a_group_taken_off_leaves_what_it_held_in_the_one_around_it():
    board = canvas(
        nodes=[sticky("s", 5, 6, parent="inner")],
        groups=[
            group("outer", 100, 100),
            group("inner", 10, 20, parent="outer"),
            group("nested", 0, 0, parent="inner"),
        ],
        edges=[{"id": "e", "source": "inner", "target": "outer"}],
    )

    layout = edited(board, {"op": "remove", "id": "inner"})

    [node] = layout["nodes"]
    assert (node["x"], node["y"], node["parent"]) == (15, 26, "outer")
    nested = next(g for g in layout["groups"] if g["id"] == "nested")
    assert (nested["x"], nested["y"], nested["parent"]) == (10, 20, "outer")
    assert layout["edges"] == []


def test_a_card_taken_off_takes_its_edges():
    board = canvas(
        nodes=[sticky("a", 0, 0), sticky("b", 300, 0), sticky("c", 600, 0)],
        edges=[
            {"id": "ab", "source": "a", "target": "b"},
            {"id": "bc", "source": "b", "target": "c"},
        ],
    )

    layout = edited(board, {"op": "remove", "id": "a"})

    assert [edge["id"] for edge in layout["edges"]] == ["bc"]


def test_a_group_can_t_go_inside_itself():
    board = canvas(groups=[group("outer", 0, 0), group("inner", 0, 0, "outer")])

    with pytest.raises(LayoutError, match="itself"):
        board.apply([{"op": "update", "id": "outer", "group": "inner"}])


def test_cards_without_a_place_go_where_nothing_is():
    board = canvas(nodes=[sticky("s", -100, 170)], kinds={ITEM: "link"})

    board.apply(
        [
            {"op": "add_item", "id": "i", "item_id": ITEM},
            {"op": "add_sticky", "id": "t"},
        ]
    )

    boxes = board.boxes()
    assert boxes[1][2] == 340
    for index, box in enumerate(boxes):
        for other in boxes[index + 1 :]:
            assert not overlaps(box, other)


def test_a_card_without_a_place_in_a_group_goes_in_it():
    board = canvas(groups=[group("g", 1000, 1000, w=800, h=600)])

    board.apply([{"op": "add_sticky", "id": "s", "group": "g"}])

    node = board.nodes["s"]
    assert 1000 <= node["x"] <= 1800 and 1000 <= node["y"] <= 1600


def test_a_pen_line_is_boxed_around_its_points():
    layout = edited(
        canvas(), {"op": "add_stroke", "points": [[100, 50], [140, 90], [120, 60]]}
    )

    [stroke] = layout["nodes"]
    assert (stroke["x"], stroke["y"], stroke["w"], stroke["h"]) == (100, 50, 40, 40)
    assert stroke["points"] == [[0, 0], [40, 40], [20, 10]]
    assert stroke["width"] == 2


def test_an_edge_keeps_what_isn_t_changed():
    board = canvas(
        nodes=[sticky("a", 0, 0), sticky("b", 300, 0)],
        edges=[
            {
                "id": "e",
                "source": "a",
                "target": "b",
                "label": "x",
                "arrow": "both",
                "stroke": "dashed",
                "color": "",
            }
        ],
    )

    layout = edited(board, {"op": "update", "id": "e", "label": "then"})

    [edge] = layout["edges"]
    assert (edge["label"], edge["arrow"], edge["stroke"]) == ("then", "both", "dashed")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"op": "paint"}, "changes[0].op"),
        ({"op": "add_group", "x": 0, "y": 0}, "needs x, y, w and h"),
        ({"op": "add_sticky", "x": 0}, "x and y together"),
        ({"op": "add_sticky", "id": "a"}, "taken"),
        ({"op": "add_sticky", "item_id": ITEM}, "doesn't take item_id"),
        ({"op": "update", "id": "a"}, "Nothing to change"),
        ({"op": "update", "id": "a", "title": "x"}, "doesn't take title"),
        ({"op": "update", "id": "nope", "x": 1}, "Nothing with id"),
        ({"op": "update", "id": "a", "group": "nope"}, "No group"),
        ({"op": "update", "id": "a", "color": "red"}, "hex color"),
        ({"op": "add_edge", "source": "a", "target": "b"}, "changes[0].target"),
        ({"op": "add_stroke", "points": [[0, 0]]}, "points"),
    ],
)
def test_changes_that_can_t_be_done_say_where(change, message):
    with pytest.raises(LayoutError, match=re.escape(message)):
        canvas(nodes=[sticky("a", 0, 0)]).apply([change])


def test_an_item_that_isn_t_there():
    with pytest.raises(UnknownItem):
        canvas().apply([{"op": "add_item", "item_id": ITEM}])


def test_an_item_goes_on_a_board_once():
    board = canvas(kinds={ITEM: "note"})
    board.apply([{"op": "add_item", "id": "first", "item_id": ITEM}])

    with pytest.raises(LayoutError, match="already on the board, as first"):
        board.apply([{"op": "add_item", "item_id": ITEM}])


def test_the_items_a_list_of_changes_adds():
    changes = [
        {"op": "add_item", "item_id": ITEM.upper()},
        {"op": "add_item", "item_id": "not an id"},
        {"op": "add_sticky"},
        "nonsense",
    ]

    assert item_ids_added(changes) == {ITEM}
