"""Tests for editing values and building the binary data again."""

from __future__ import annotations

import typing as t

import construct as cs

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
