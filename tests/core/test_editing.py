"""Tests for editing values and building the binary data again."""

from __future__ import annotations

import typing as t

import construct as cs
import pytest

from tests.core.headless_editor import HeadlessEditor, from_hex

this: t.Any = cs.this


def test_prefixed_array() -> None:
    construct = cs.Struct("a" / cs.Byte, "items" / cs.PrefixedArray(cs.Byte, cs.Int16ub), "tail" / cs.Byte)
    editor = HeadlessEditor(construct, from_hex("01 02 0003 0004 05"))
    editor.edit("a", 9)
    assert editor.build_error is None
    assert editor.binary == from_hex("09 02 0003 0004 05")


def test_shared_enum_values_have_own_metadata() -> None:
    editor = HeadlessEditor(cs.Struct("x" / cs.Array(2, cs.Enum(cs.Byte, X=0))), from_hex("00 00"))
    ranges = []
    for name in ("x.[0]", "x.[1]"):
        metadata = editor.entry(name).obj_metadata
        assert metadata is not None
        ranges.append(metadata["byte_range"])
    assert ranges == [(0, 1), (1, 2)]


@pytest.mark.parametrize("option, rows", [(1, {"p", "p.a"}), (2, {"p"})])
def test_select_below_conditional(option: int, rows: t.Set[str]) -> None:
    payload = cs.If(this.s > 0, cs.Select(cs.Struct("a" / cs.Const(b"\x01")), cs.Byte))
    editor = HeadlessEditor(cs.Struct("s" / cs.Byte, "p" / payload), bytes([1, option]))
    assert set(editor.rows()) == {"", "s"} | rows


def test_list_view_of_inactive_branch() -> None:
    element = cs.Struct("kind" / cs.Byte, "val" / cs.Switch(this.kind, {1: cs.Byte, 2: cs.Int16ub}))
    cases: t.Any = {1: cs.Struct("items" / cs.Array(1, element)), 2: cs.Struct("status" / cs.Byte)}
    editor = HeadlessEditor(cs.Struct("type" / cs.Byte, "msg" / cs.Switch(this.type, cases)), from_hex("01 01 11"))
    editor.enable_list_view(editor.entry("msg.items"))

    editor.parse(from_hex("02 07"))
    assert editor.rows()["msg.status"] == "7"
    assert editor._get_list_viewed_column_count() == 0  # pyright: ignore[reportPrivateUsage]

    editor.parse(from_hex("01 01 11"))
    assert editor._get_list_viewed_column_count() == 2  # pyright: ignore[reportPrivateUsage]


def test_external_data_clears_history() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte), from_hex("00"))
    editor.edit("a", 1)
    assert editor.model.command_processor.can_undo() is True
    editor.parse(from_hex("05"))
    assert editor.model.command_processor.can_undo() is False
    editor.edit("a", 1)
    editor.change_construct(cs.Struct("b" / cs.Byte))
    assert editor.model.command_processor.can_undo() is False


def test_changed_context_clears_history() -> None:
    construct = cs.Struct("a" / cs.Byte, "crc" / cs.If(this._params.crc, cs.Byte), "b" / cs.Byte)
    editor = HeadlessEditor(construct, from_hex("01 cc 02"), crc=True)
    editor.contextkw = {"crc": False}
    editor.edit("a", 5)
    assert editor.binary == from_hex("05 02")
    assert editor.model.command_processor.can_undo() is False


def test_undo_restores_bytes_that_are_not_part_of_the_struct() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), from_hex("01 02 aabbcc"))
    editor.edit("a", 500)
    assert editor.binary == from_hex("01 02 aabbcc")
    editor.undo()
    assert editor.build_error is None
    assert editor.binary == from_hex("01 02 aabbcc")

    editor.edit("a", 5)
    assert editor.binary == from_hex("05 02")
    editor.undo()
    assert editor.binary == from_hex("01 02 aabbcc")
    editor.redo()
    assert editor.binary == from_hex("05 02")


def test_undo_after_multiple_failed_builds() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), from_hex("01 02"))
    editor.edit("a", 500)
    editor.edit("b", 7)
    editor.edit("a", 3)
    assert editor.binary == from_hex("03 07")
    editor.undo()
    assert editor.build_error is not None
    assert editor.binary == from_hex("01 02")
    assert editor.rows()["a"] == "500"
    assert editor.rows()["b"] == "7"
    editor.undo()
    editor.undo()
    assert editor.build_error is None
    assert editor.rows()["b"] == "2"
    assert editor.binary == from_hex("01 02")


def test_unchanged_value_keeps_redo() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), from_hex("01 02"))
    editor.edit("a", 5)
    editor.undo()
    editor.edit("b", 2)
    assert editor.model.command_processor.can_redo() is True


def test_nested_undo_is_deferred() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte), from_hex("01"))
    editor.edit("a", 2)
    editor.edit("a", 3)

    nested = [editor.undo]
    editor.on_root_obj_changed.append(lambda _: nested.pop()() if nested else None)
    editor.undo()
    assert editor.binary == from_hex("01")
    editor.redo()
    editor.redo()
    assert editor.binary == from_hex("03")


def test_deferred_actions_are_executed_after_an_error() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte), from_hex("01"))
    editor.edit("a", 2)
    editor.edit("a", 3)
    nested = [editor.undo]

    def listener(_: t.Any) -> None:
        if nested:
            nested.pop()()
            raise RuntimeError("listener failed")

    editor.on_root_obj_changed.append(listener)
    with pytest.raises(RuntimeError, match="listener failed"):
        editor.undo()
    assert editor.binary == from_hex("01")


def test_set_to_default() -> None:
    editor = HeadlessEditor(cs.Struct("a" / cs.Byte, "b" / cs.Default(cs.Byte, 9)), from_hex("01 02"))
    editor.edit("a", 5)
    editor.set_entry_to_default(editor.entry("b"))
    assert editor.binary == from_hex("05 09")
    editor.edit("a", 6)
    editor.undo()
    assert editor.binary == from_hex("05 09")
    editor.undo()
    assert editor.binary == from_hex("05 02")


def test_rows_are_still_readable_after_a_failed_build() -> None:
    # only the value 5 is valid, so the other branch cannot be built
    only_five = cs.ExprAdapter(cs.Byte, lambda obj, ctx: {5: 5}[obj], lambda obj, ctx: {5: 5}[obj])
    payload = cs.Switch(this.header.k, {0: cs.Struct("a" / cs.Byte), 1: cs.Struct("b" / only_five)})
    editor = HeadlessEditor(cs.Struct("header" / cs.Struct("k" / cs.Byte), "p" / payload), from_hex("00 2a"))
    editor.edit("header.k", 1)
    assert editor.build_error is not None
    assert editor.rows()["p.a"] == "42"


def test_condition_is_evaluated_once() -> None:
    payload = cs.IfThenElse(lambda ctx: ctx._io.read(1) == b"\x01", cs.Byte, cs.Int16ub)
    construct = cs.Struct("s" / cs.Byte, "p" / payload, "t" / cs.Byte)
    editor = HeadlessEditor(construct, from_hex("00 01 05 06 07"))
    assert editor.rows() == {"": "", "s": "0", "p": "5", "t": "6"}
