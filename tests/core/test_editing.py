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
