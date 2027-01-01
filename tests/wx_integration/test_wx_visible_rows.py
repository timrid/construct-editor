"""Integration tests for editing rows, after the displayed rows have changed.

wx raises an "invalid item" assertion, if a changed entry is mapped to a row
that is not part of the displayed tree.
"""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import importlib
import pkgutil
import typing as t

import construct as cs
import pytest
import wx

import construct_editor.gallery
from construct_editor.core.entries import EntryConstruct
from construct_editor.core.model import ConstructEditorColumn, IntegerFormat
from construct_editor.gallery import GalleryItem
from construct_editor.wx_widgets.wx_construct_editor import ValueFromEditorCtrl
from construct_editor.wx_widgets.wx_construct_hex_editor import WxConstructHexEditor
from tests.wx_integration.wx_test_helpers import WxTestHarness

Construct: t.TypeAlias = "cs.Construct[t.Any, t.Any]"


def _make_panel(harness: WxTestHarness, construct: Construct, binary: bytes = b"") -> WxConstructHexEditor:
    panel = WxConstructHexEditor(harness.frame, construct, binary=binary)
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(panel, 1, wx.EXPAND)
    harness.frame.SetSizer(sizer)
    harness.frame.Layout()
    panel.construct_editor.expand_all()  # only rows that are really displayed can be edited
    return panel


def _find_row(panel: WxConstructHexEditor, *names: str) -> EntryConstruct:
    """Get the displayed row with the given path below the root."""
    entry = panel.model.get_children(None)[0]
    for name in names:
        entry = next(child for child in panel.model.get_children(entry) if child.name == name)
    return entry


def _edit(harness: WxTestHarness, panel: WxConstructHexEditor, entry: EntryConstruct, value: t.Any) -> None:
    """Edit an entry the same way as wx does, when an editor control is closed."""
    model = panel.construct_editor._model
    item = model.entry_to_dvc_item(entry)
    assert model.ChangeValue(ValueFromEditorCtrl(value), item, ConstructEditorColumn.Value)
    harness.wait_ms(50)  # the binary is updated via `wx.CallAfter`


_INNER = cs.Struct("x" / cs.Byte)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(cs.IfThenElse(cs.this.s == 0, _INNER, cs.Struct("y" / cs.Byte)), id="IfThenElse"),
        pytest.param(cs.Switch(cs.this.s, {0: _INNER, 1: cs.Struct("y" / cs.Byte)}), id="Switch"),
        pytest.param(cs.Optional(_INNER), id="Optional"),
        pytest.param(cs.Padded(1, cs.If(cs.this.s == 0, _INNER)), id="Padded-If"),
    ],
)
def test_edit_after_structure_was_shown_without_data(wx_harness: WxTestHarness, payload: Construct) -> None:
    panel = _make_panel(wx_harness, cs.Struct("s" / cs.Byte, "p" / payload))

    panel.binary = b"\x00\x01"
    _edit(wx_harness, panel, _find_row(panel, "p", "x"), 5)

    assert panel.binary == b"\x00\x05"


def test_edit_displayed_row_after_failed_build(wx_harness: WxTestHarness) -> None:
    construct = cs.Struct(
        "header" / cs.Struct("wide" / cs.Byte),
        "body" / cs.IfThenElse(cs.this.header.wide == 1, cs.Struct("v" / cs.Int16ub), cs.Struct("v" / cs.Byte)),
    )
    panel = _make_panel(wx_harness, construct, b"\x01\x03\xe8")
    body = _find_row(panel, "body")
    displayed_v = _find_row(panel, "body", "v")

    # 1000 does not fit into a Byte, so the build fails and the old rows stay
    _edit(wx_harness, panel, _find_row(panel, "header", "wide"), 0)
    assert panel.binary == b"\x01\x03\xe8"

    panel.construct_editor.select_entry(body)
    _edit(wx_harness, panel, displayed_v, 5)

    assert panel.binary == b"\x00\x05"


def test_undo_in_previous_branch_of_nested_switch(wx_harness: WxTestHarness) -> None:
    switch = cs.Switch(
        cs.this.header.k,
        {
            0: cs.Struct("na" / cs.Struct("v" / cs.Byte)),
            1: cs.Struct("nb" / cs.Struct("v" / cs.Byte)),
        },
    )
    construct = cs.Struct("header" / cs.Struct("k" / cs.Byte), "p" / cs.If(True, switch))
    panel = _make_panel(wx_harness, construct, b"\x00\x2a")
    k = _find_row(panel, "header", "k")
    displayed_v = _find_row(panel, "p", "na", "v")

    _edit(wx_harness, panel, k, 1)  # the build fails, because "nb" is missing
    _edit(wx_harness, panel, displayed_v, 7)
    panel.model.integer_format = IntegerFormat.Hex
    panel.construct_editor.reload()
    panel.model.command_processor.undo()
    panel.model.command_processor.undo()

    assert panel.root_obj.header.k == 0
    assert panel.root_obj.p.na.v == 0x2A


def test_undo_shows_the_previous_binary_if_changes_cannot_be_built(wx_harness: WxTestHarness) -> None:
    panel = _make_panel(wx_harness, cs.Struct("a" / cs.Byte, "b" / cs.Byte), b"\x01\x02")
    _edit(wx_harness, panel, _find_row(panel, "a"), 500)
    _edit(wx_harness, panel, _find_row(panel, "a"), 3)
    assert panel.binary == b"\x03\x02"

    panel.construct_editor.undo()
    assert panel.binary == b"\x01\x02"
    assert panel.root_obj.a == 500


def test_nested_condition_in_inactive_branch(wx_harness: WxTestHarness) -> None:
    inner = cs.Struct("kind" / cs.Byte, "inner" / cs.If(cs.this.kind == 1, cs.Byte))
    construct = cs.Struct("has" / cs.Byte, "opt" / cs.If(cs.this.has == 1, inner))
    panel = _make_panel(wx_harness, construct, b"\x00")

    panel.binary = b"\x01\x01\x05"
    panel.construct_editor.expand_all()
    _edit(wx_harness, panel, _find_row(panel, "has"), 0)

    assert panel.binary == b"\x00"


def test_empty_array_with_index_dependent_condition(wx_harness: WxTestHarness) -> None:
    def get_type(ctx: t.Any) -> t.Any:
        return ctx.types[ctx._index]

    construct = cs.Struct(
        "n" / cs.Byte,
        "types" / cs.Array(cs.this.n, cs.Byte),
        "items" / cs.Array(cs.this.n, cs.Switch(get_type, {0: cs.Byte, 1: cs.Int16ub})),
    )
    panel = _make_panel(wx_harness, construct, b"\x00")

    assert panel.model.get_children(_find_row(panel, "items")) == []


def test_array_rows_stay_expanded_when_switching_branches(wx_harness: WxTestHarness) -> None:
    items = cs.Struct("n" / cs.Byte, "items" / cs.Array(cs.this.n, cs.Struct("x" / cs.Byte)))
    construct = cs.Struct("sel" / cs.Byte, "p" / cs.IfThenElse(cs.this.sel == 0, items, cs.Struct("b" / cs.Byte)))
    binary = b"\x00\x03\x0a\x0b\x0c"
    panel = _make_panel(wx_harness, construct, binary)
    second = panel.model.get_children(_find_row(panel, "p", "items"))[1]
    assert second.row_expanded is True

    panel.binary = b"\x01\x05"
    panel.binary = binary

    assert panel.model.get_children(_find_row(panel, "p", "items"))[1].row_expanded is True


_GALLERY_MODULES = [module.name for module in pkgutil.iter_modules(construct_editor.gallery.__path__)]


def _is_parsable(gallery_item: GalleryItem, binary: bytes) -> bool:
    # some examples are invalid on purpose or by accident (eg. "Zeros" of NullTerminated)
    try:
        gallery_item.construct.parse(binary, **gallery_item.contextkw)
    except cs.ConstructError:
        return False
    return True


@pytest.mark.parametrize("module_name", _GALLERY_MODULES)
def test_gallery_examples_can_be_loaded(wx_harness: WxTestHarness, module_name: str) -> None:
    module = importlib.import_module(f"construct_editor.gallery.{module_name}")
    gallery_item: GalleryItem = module.gallery_item

    for binary in [b"", *gallery_item.example_binarys.values()]:
        panel = WxConstructHexEditor(wx_harness.frame, gallery_item.construct, gallery_item.contextkw, binary)
        assert (panel.root_obj is not None) is _is_parsable(gallery_item, binary)

        # Load the example again, after the structure was shown without data
        panel.change_binary(b"")
        panel.change_binary(binary)
        assert (panel.root_obj is not None) is _is_parsable(gallery_item, binary)
        panel.Destroy()
