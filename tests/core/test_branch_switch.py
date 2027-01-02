"""Tests for editing values that switch the active branch of an `IfThenElse` or `Switch`."""

from __future__ import annotations

import typing as t

import construct as cs
import pytest

import construct_editor.gallery.test_ifthenelse as gallery_ifthenelse
from tests.core.headless_editor import HeadlessEditor, from_hex

this: t.Any = cs.this

_A = cs.Struct("a" / cs.Byte)
_B = cs.Struct("b" / cs.Int16ub)


def _switch(key: t.Any, old: t.Any = _A, new: t.Any = _B) -> t.Any:
    return cs.Switch(key, {0: old, 1: new})


@pytest.mark.parametrize(
    "construct, binary, path, expected",
    [
        pytest.param(gallery_ifthenelse.constr, "00 0001 0002", "choice", "01 00000000", id="gallery"),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, _A, _B)), "00 2a", "s", "01 0000", id="IfThenElse"),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / _switch(this.s), "t" / cs.Byte), "00 2a 77", "s", "01 0000 77", id="Switch"),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / cs.If(this.s == 1, _B)), "00", "s", "01 0000", id="If"),
        pytest.param(cs.Struct("h" / cs.Struct("s" / cs.Byte), "p" / _switch(this.h.s)), "00 2a", "h.s", "01 0000", id="other struct"),
        pytest.param(cs.Struct("s" / cs.Byte, "c" / cs.Struct("p" / _switch(this._.s))), "00 2a", "s", "01 0000", id="parent struct"),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / cs.Array(2, _switch(this.s))), "00 2a2b", "s", "01 0000 0000", id="array"),
        pytest.param(
            cs.Struct("s" / cs.Byte, "n" / cs.Byte, "p" / _switch(this.s, new=cs.Struct("b" / cs.Bytes(this._.n)))),
            "00 03 2a",
            "s",
            "01 03 000000",
            id="size depends on context",
        ),
        pytest.param(
            cs.Struct("s" / cs.Byte, "len" / cs.Rebuild(cs.Byte, cs.len_(this.p)), "p" / _switch(this.s, cs.Bytes(1), cs.Bytes(3))),
            "00 01 2a",
            "s",
            "01 03 000000",
            id="length in front of the conditional",
        ),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / _switch(this.s, _A, _A)), "00 2a", "s", "01 2a", id="same struct keeps data"),
        pytest.param(cs.Struct("s" / cs.Byte, "p" / _switch(this.s, cs.Byte, cs.Int16ub)), "00 2a", "s", "01 002a", id="value is kept"),
        pytest.param(
            cs.BitStruct(
                "s" / cs.BitsInteger(4), "p" / _switch(this.s, cs.BitsInteger(4), cs.Struct("x" / cs.Bit, "y" / cs.BitsInteger(3)))
            ),
            "0f",
            "s",
            "10",
            id="bitwise",
        ),
    ],
)
def test_switch_undo_redo(construct: t.Any, binary: str, path: str, expected: str) -> None:
    editor = HeadlessEditor(construct, from_hex(binary))
    editor.edit(path, 1)
    assert editor.build_error is None
    assert editor.parse_error is None
    assert editor.binary == from_hex(expected)

    editor.undo()
    assert editor.binary == from_hex(binary)
    editor.redo()
    assert editor.binary == from_hex(expected)


def test_same_branch_keeps_data() -> None:
    editor = HeadlessEditor(cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s < 2, _A, _B)), from_hex("00 2a"))
    editor.edit("s", 1)
    assert editor.binary == from_hex("01 2a")


@pytest.mark.parametrize(
    "new",
    [
        pytest.param(cs.Struct("g" / cs.GreedyBytes), id="no fixed size"),
        # the keys of the old struct must not be built as strings
        pytest.param(cs.PrefixedArray(cs.Byte, cs.PascalString(cs.Byte, "utf8")), id="misinterpreted object"),
        pytest.param(cs.Struct("c" / cs.Const(b"X")), id="zero is not valid"),
        pytest.param(cs.Bytes(0xFFFFFFFF), id="too large"),
    ],
)
def test_error_if_no_zeroed_object_is_available(new: t.Any) -> None:
    editor = HeadlessEditor(cs.Struct("s" / cs.Byte, "p" / _switch(this.s, new=new)), from_hex("00 2a"))
    editor.edit("s", 1)
    assert editor.build_error is not None
    assert "cannot create a zeroed object" in str(editor.build_error)
    assert editor.binary == from_hex("00 2a")
    assert editor.rows()["p.a"] == "42"

    editor.edit("s", 0)
    assert editor.build_error is None
    assert editor.binary == from_hex("00 2a")
