"""Tests for editing values that switch the active branch of an `IfThenElse` or `Switch`."""

from __future__ import annotations

import dataclasses
import time
import typing as t

import construct as cs
import construct_typed as cst
import pytest

import construct_editor.gallery.example_cmd_resp as example_cmd_resp
import construct_editor.gallery.example_ipstack as example_ipstack
import construct_editor.gallery.test_ifthenelse as gallery_ifthenelse
import construct_editor.gallery.test_select_complex as gallery_select_complex
from construct_editor.core.branch_switch import BranchSwitchError
from construct_editor.core.construct_editor import ConstructEditor
from construct_editor.core.entries import EntryConstruct
from construct_editor.core.model import ConstructEditorColumn, ConstructEditorModel
from construct_editor.core.preprocessor import include_metadata

this: t.Any = cs.this


class _Model(ConstructEditorModel):
    def on_value_changed(self, entry: EntryConstruct) -> None:
        pass


class _Editor(ConstructEditor):
    """Editor without a GUI, that rebuilds the binary after each change like the `WxConstructHexEditor`."""

    def __init__(self, construct: t.Any, binary: bytes, **contextkw: t.Any) -> None:
        self.build_error: Exception | None = None
        self.parse_error: Exception | None = None
        self.contextkw = contextkw
        self.binary = binary
        super().__init__(construct, _Model())
        self.on_root_obj_changed.append(lambda _: self._rebuild())
        self.parse(binary, **contextkw)
        assert self.parse_error is None

    def _rebuild(self) -> None:
        try:
            self.binary = self.build(**self.contextkw)
        except Exception:
            self.binary = self.model.binary or self.binary

    def reload(self) -> None:
        self.model.reset_visible_rows()
        self._get_list_viewed_column_count()
        self.rows()

    def show_parse_error_message(self, msg: str | None, ex: Exception | None) -> None:
        self.parse_error = ex

    def show_build_error_message(self, msg: str | None, ex: Exception | None) -> None:
        self.build_error = ex

    def show_status(self, path_info: str, bytes_info: str) -> None: ...

    def get_selected_entry(self) -> EntryConstruct | None: ...

    def select_entry(self, entry: EntryConstruct) -> None: ...

    def _put_to_clipboard(self, txt: str) -> None: ...

    def _get_from_clipboard(self) -> str | None: ...

    def expand_entry(self, entry: EntryConstruct) -> None: ...

    def collapse_entry(self, entry: EntryConstruct) -> None: ...

    # helpers #################################################################
    def rows(self) -> t.Dict[str, str]:
        """Read all rows like the view does it."""
        rows: t.Dict[str, str] = {}

        def add(entry: EntryConstruct) -> None:
            rows[".".join(entry.path[1:])] = entry.obj_str
            assert entry.typ_str is not None
            assert entry.obj_view_settings is not None
            for child in self.model.get_children(entry):
                add(child)

        for root in self.model.get_children(None):
            add(root)
        return rows

    def entry(self, path: str) -> EntryConstruct:
        entry = self.model.get_children(None)[0]
        for name in path.split("."):
            entry = next(e for e in self.model.get_children(entry) if e.name == name)
        return entry

    def edit(self, path: str, value: t.Any) -> None:
        self.model.set_value(value, self.entry(path), ConstructEditorColumn.Value)
        self.on_root_obj_changed.fire(self.root_obj)
        self.rows()


def _h(txt: str) -> bytes:
    return bytes.fromhex(txt)


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(cs.IfThenElse(this.s < 2, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Int16ub)), id="IfThenElse"),
        pytest.param(cs.Switch(this.s // 2, {0: cs.Struct("a" / cs.Byte), 1: cs.Struct("b" / cs.Int16ub)}), id="Switch"),
    ],
)
def test_switch_undo_redo(payload: t.Any) -> None:
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 2a"))

    editor.edit("s", 1)
    assert editor.binary == _h("01 2a")  # still the same branch
    editor.edit("s", 2)
    assert editor.binary == _h("02 0000")
    assert "p.b" in editor.rows()
    editor.edit("p.b", 5)
    assert editor.binary == _h("02 0005")

    editor.undo()
    assert editor.binary == _h("02 0000")
    editor.undo()
    assert editor.binary == _h("01 2a")
    editor.undo()
    assert editor.binary == _h("00 2a")
    editor.undo()
    assert editor.binary == _h("00 2a")

    editor.redo()
    editor.redo()
    editor.redo()
    assert editor.binary == _h("02 0005")


def test_external_data_clears_history() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte), _h("00"))
    editor.edit("a", 1)
    assert editor.model.command_processor.can_undo() is True
    editor.parse(_h("05"))
    assert editor.model.command_processor.can_undo() is False
    editor.edit("a", 1)
    editor.change_construct(cs.Struct("b" / cs.Byte))
    assert editor.model.command_processor.can_undo() is False


def test_unnamed_conditional_does_not_block_edits() -> None:
    editor = _Editor(
        cs.Struct("version" / cs.Byte, cs.If(this.version > 1, cs.Padding(2)), "value" / cs.Byte), _h("02 0000 07")
    )
    editor.edit("value", 9)
    assert editor.binary == _h("02 0000 09")
    editor.edit("version", 1)
    assert editor.binary == _h("01 09")


def test_same_struct_in_multiple_cases_keeps_data() -> None:
    echo = cs.Struct("id" / cs.Int16ub, "data" / cs.GreedyBytes)
    editor = _Editor(cs.Struct("type" / cs.Byte, "p" / cs.Switch(this.type, {0: echo, 8: echo})), _h("08 1234 aabb"))
    editor.edit("type", 0)
    assert editor.binary == _h("00 1234 aabb")


def test_branch_with_other_width_keeps_value() -> None:
    construct = cs.Struct("ext" / cs.Flag, "len" / cs.IfThenElse(this.ext, cs.Int16ub, cs.Byte), "data" / cs.Bytes(this.len))
    editor = _Editor(construct, _h("00 03 aabbcc"))
    editor.edit("ext", True)
    assert editor.binary == _h("01 0003 aabbcc")


@pytest.mark.parametrize("typo", ["O", 300])
def test_typo_keeps_payload(typo: t.Any) -> None:
    binary = _h("00 01 02 01 02")
    editor = _Editor(gallery_ifthenelse.constr, binary)
    editor.edit("choice", typo)
    assert editor.build_error is not None
    assert editor.binary == binary
    editor.edit("choice", 0)
    assert editor.build_error is None
    assert editor.binary == binary


def test_raising_condition_does_not_lock_the_struct() -> None:
    payload = cs.IfThenElse(this.s < 2, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Byte))
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 2a"))
    editor.edit("s", "abc")
    assert editor.build_error is not None
    assert editor.model.command_processor.can_undo() is True
    editor.edit("s", 1)
    assert editor.build_error is None
    assert editor.binary == _h("01 2a")


def test_failed_switch_keeps_rows_and_payload() -> None:
    impossible = cs.Struct("x" / cs.ExprAdapter(cs.Byte, lambda obj, ctx: 1 // obj, lambda obj, ctx: obj))
    payload = cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Int32ub), impossible)
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 12345678"))
    editor.edit("s", 1)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("00 12345678")
    editor.reload()
    assert "p.a" in editor.rows()
    editor.edit("s", 0)
    assert editor.binary == _h("00 12345678")


def test_branch_without_fixed_size() -> None:
    branch = cs.Struct("n" / cs.VarInt, "s" / cs.CString("utf8"), "p" / cs.PascalString(cs.Byte, "utf8"), "g" / cs.GreedyBytes)
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), branch)), _h("00 2a"))
    editor.edit("s", 1)
    assert editor.binary == _h("01 00 00 00")
    editor.undo()
    assert editor.binary == _h("00 2a")


def test_enum_selector_in_repeated_records() -> None:
    record = cs.Struct(
        "type" / cs.Enum(cs.Byte, X=0, Y=1),
        "value" / cs.Switch(this.type, {"X": cs.Struct("a" / cs.Byte), "Y": cs.Struct("b" / cs.Byte)}),
    )
    editor = _Editor(cs.Struct("recs" / cs.Array(2, record)), _h("00 2a 00 2b"))
    root_obj: t.Any = editor.root_obj
    editor.edit("recs.[0].type", cs.EnumIntegerString.new(1, "Y"))
    assert root_obj.recs[1].type == "X"
    assert editor.build_error is None
    assert editor.binary == _h("01 00 00 2b")
    assert "recs.[0].value.b" in editor.rows()
    assert "recs.[1].value.a" in editor.rows()


def test_shared_enum_values_have_own_metadata() -> None:
    editor = _Editor(cs.Struct("x" / cs.Array(2, cs.Enum(cs.Byte, X=0))), _h("00 00"))
    ranges = []
    for name in ("x.[0]", "x.[1]"):
        metadata = editor.entry(name).obj_metadata
        assert metadata is not None
        ranges.append(metadata["byte_range"])
    assert ranges == [(0, 1), (1, 2)]


def test_condition_depends_on_computed() -> None:
    construct = cs.Struct(
        "hdr" / cs.Byte,
        "ver" / cs.Computed(this.hdr >> 4),
        "opt" / cs.If(this.hdr & 1, cs.Int16ub),
        "p" / cs.Switch(this.ver, {4: cs.Struct("a" / cs.Int32ub), 6: cs.Struct("x" / cs.Byte)}),
        "tail" / cs.Int16ub,
    )
    editor = _Editor(construct, _h("40 11223344 5566"))
    editor.edit("hdr", 0x61)
    assert editor.binary == _h("61 0000 00 5566")
    assert editor.rows()["tail"] == str(0x5566)


@dataclasses.dataclass
class _Header(cst.DataclassMixin):
    raw: int = cst.csfield(cs.Byte)
    version: t.Any = cst.csfield_noinit(cs.Computed(this.raw >> 4))


def test_condition_depends_on_computed_of_other_dataclass() -> None:
    construct = cs.Struct(
        "header" / cst.DataclassStruct(_Header),
        "p" / cs.Switch(this.header.version, {4: cs.Struct("a" / cs.Int16ub), 6: cs.Struct("x" / cs.Byte)}),
    )
    editor = _Editor(construct, _h("40 1122"))
    editor.edit("header.raw", 0x60)
    assert editor.binary == _h("60 00")


def test_condition_depends_on_kept_conditional() -> None:
    construct = cs.Struct(
        "ext" / cs.Flag,
        "kind" / cs.IfThenElse(this.ext, cs.Int16ub, cs.Byte),
        "body" / cs.Switch(this.kind, {0: cs.Struct("b1" / cs.Byte, "b2" / cs.Byte), 1: cs.Struct("a" / cs.Int16ub)}),
    )
    editor = _Editor(construct, _h("00 01 0011"))
    editor.edit("ext", True)
    assert editor.binary == _h("01 0001 0011")


_CONDITIONAL = cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Byte))
_PARENT_CONDITIONAL = cs.IfThenElse(this._.s == 0, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Byte))


@pytest.mark.parametrize(
    "payload, old, new",
    [
        pytest.param(cs.FixedSized(3, _CONDITIONAL), "2a0000", "000000", id="FixedSized"),
        pytest.param(cs.Prefixed(cs.Byte, _CONDITIONAL), "012a", "0100", id="Prefixed"),
        pytest.param(cs.Padded(2, _CONDITIONAL), "2a00", "0000", id="Padded"),
        pytest.param(cs.Array(2, _CONDITIONAL), "2a2b", "0000", id="Array"),
        pytest.param(cs.GreedyRange(_CONDITIONAL), "2a2b", "0000", id="GreedyRange"),
        pytest.param(cs.Select(_CONDITIONAL, cs.GreedyBytes), "2a", "00", id="Select"),
        pytest.param(cs.If(True, _CONDITIONAL), "2a", "00", id="nested conditional"),
        pytest.param(cs.Struct("x" / _PARENT_CONDITIONAL), "2a", "00", id="child struct"),
    ],
)
def test_wrapped_conditionals(payload: t.Any, old: str, new: str) -> None:
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00" + old))
    editor.edit("s", 1)
    assert editor.build_error is None
    assert editor.binary == _h("01" + new)
    editor.undo()
    assert editor.binary == _h("00" + old)


def test_bitwise_conditional() -> None:
    bits = cs.BitStruct(
        "s" / cs.BitsInteger(4),
        "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Nibble), cs.Struct("b" / cs.BitsInteger(2), "c" / cs.BitsInteger(2))),
    )
    editor = _Editor(cs.Struct("bits" / bits), _h("0a"))
    editor.edit("bits.s", 1)
    assert editor.binary == _h("10")


def test_gallery_select_complex() -> None:
    editor = _Editor(gallery_select_complex.constr, gallery_select_complex.gallery_item.example_binarys["Big"])
    editor.edit("is_big", 0)
    assert editor.binary == bytes(7)
    assert "data.small_width" in editor.rows()


def test_gallery_cmd_resp() -> None:
    editor = _Editor(example_cmd_resp.constr, bytes(6), cmd_code=example_cmd_resp.CmdCode.Command1)
    editor.edit("status_code", example_cmd_resp.StatusCode.Error1)
    assert editor.binary == _h("01000000") + bytes(8)
    assert "data.e1" in editor.rows()


def test_gallery_icmp_keeps_payload() -> None:
    binary = _h("08 00 1234 0001 0002") + bytes(range(32))
    editor = _Editor(example_ipstack.icmp_header, binary)
    editor.edit("type", cs.EnumIntegerString.new(0, "Echo_reply"))
    assert editor.binary == b"\x00" + binary[1:]


def test_defaults_are_used() -> None:
    branch = cs.Struct("ver" / cs.Default(cs.Byte, 3), "b" / cs.Default(cs.Byte, 9), "c" / cs.Byte)
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), branch)), _h("00 2a"))
    editor.edit("s", 1)
    assert editor.binary == _h("01 03 09 00")


@dataclasses.dataclass
class _Ping(cst.DataclassMixin):
    seq: int = cst.csfield(cs.Byte)


@dataclasses.dataclass
class _Data(cst.DataclassMixin):
    magic: bytes = cst.csfield_const(cs.Bytes(2), b"DT")
    kind: int = cst.csfield(cs.OneOf(cs.Byte, [3, 4]))
    count: t.Any = cst.csfield_noinit(cs.Rebuild(cs.Byte, cs.len_(this.items)))
    items: t.List[int] = cst.csfield(cs.Array(this.count, cs.Byte))
    outer: bytes = cst.csfield(cs.Bytes(this._.n))


def test_constants_and_parent_context() -> None:
    payload = cs.Switch(this.s, {0: cst.DataclassStruct(_Ping), 1: cst.DataclassStruct(_Data)})
    editor = _Editor(cs.Struct("n" / cs.Byte, "s" / cs.Byte, "p" / payload), _h("02 00 07"))
    editor.edit("s", 1)
    assert editor.build_error is None
    assert editor.binary == _h("02 01") + b"DT" + _h("03 00 0000")
    editor.undo()
    assert editor.binary == _h("02 00 07")


def test_peek_selector_does_not_delete_payload() -> None:
    cases: t.Any = {
        1: cs.Struct("tag" / cs.Byte, "len" / cs.Byte, "a" / cs.Int32ub),
        2: cs.Struct("tag" / cs.Byte, "flags" / cs.Int16ub),
    }
    editor = _Editor(cs.Struct("tag" / cs.Peek(cs.Byte), "msg" / cs.Switch(this.tag, cases)), _h("01 04 deadbeef"))
    for tag in (2, 9):
        editor.edit("tag", tag)
        assert isinstance(editor.build_error, BranchSwitchError)
        assert editor.binary == _h("01 04 deadbeef")
    editor.edit("tag", 1)
    assert editor.build_error is None


def test_peek_selector_with_compatible_change() -> None:
    message = cs.Struct("tag" / cs.Byte, "a" / cs.Byte)
    editor = _Editor(cs.Struct("tag" / cs.Peek(cs.Byte), "msg" / cs.If(this.tag == 1, message)), _h("01 2a"))
    editor.edit("tag", 5)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("01 2a")


def test_pointer_does_not_overwrite_other_data() -> None:
    cases: t.Any = {
        0: cs.Struct("a" / cs.Int16ub),
        1: cs.Struct("off" / cs.Int16ub, "rec" / cs.Pointer(this.off, cs.Int16ub)),
    }
    construct = cs.Struct("magic" / cs.Const(b"MZ"), "kind" / cs.Byte, "p" / cs.Switch(this.kind, cases))
    editor = _Editor(construct, _h("4d5a 00 1234"))
    editor.edit("kind", 1)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("4d5a 00 1234")
    editor.edit("kind", 0)
    assert editor.binary == _h("4d5a 00 1234")


def test_list_view_in_inactive_branch() -> None:
    element = cs.Struct("kind" / cs.Byte, "val" / cs.Switch(this.kind, {1: cs.Byte, 2: cs.Int16ub}))
    cases: t.Any = {1: cs.Struct("n" / cs.Byte, "tlvs" / cs.Array(this.n, element)), 2: cs.Struct("status" / cs.Byte)}
    editor = _Editor(cs.Struct("type" / cs.Byte, "seq" / cs.Byte, "msg" / cs.Switch(this.type, cases)), _h("01 07 02 0111 022233"))
    editor.enable_list_view(editor.entry("msg.tlvs"))
    count = editor._get_list_viewed_column_count()  # pyright: ignore[reportPrivateUsage]
    assert count == 2

    editor.edit("type", 2)
    editor.edit("seq", 9)
    assert editor.binary == _h("02 09 00")

    editor.undo()
    editor.undo()
    assert editor.binary == _h("01 07 02 0111 022233")
    assert editor._get_list_viewed_column_count() == 2  # pyright: ignore[reportPrivateUsage]


def test_stop_if_in_new_branch() -> None:
    payload = cs.IfThenElse(this.s == 0, cs.Byte, cs.StopIf(True))
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload, "tail" / cs.Byte), _h("00 2a 01"))
    root_obj: t.Any = editor.root_obj
    root_obj.s = 1
    # rows of missing fields cannot be shown, so only the build is tested
    binary = editor._build_and_check({}).binary  # pyright: ignore[reportPrivateUsage]
    assert binary == _h("01")


# Edits without a switched branch have to work like before ####################
def test_undo_restores_bytes_that_are_not_part_of_the_struct() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), _h("01 02 aabbcc"))
    editor.edit("a", 500)
    assert editor.binary == _h("01 02 aabbcc")
    editor.undo()
    assert editor.build_error is None
    assert editor.binary == _h("01 02 aabbcc")

    editor.edit("a", 5)
    assert editor.binary == _h("05 02")
    editor.undo()
    assert editor.binary == _h("01 02 aabbcc")
    editor.redo()
    assert editor.binary == _h("05 02")


def test_undo_after_multiple_failed_builds() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), _h("01 02"))
    editor.edit("a", 500)
    editor.edit("b", 7)
    editor.edit("a", 3)
    assert editor.binary == _h("03 07")
    editor.undo()
    assert editor.build_error is not None
    assert editor.binary == _h("01 02")
    assert editor.rows()["a"] == "500"
    assert editor.rows()["b"] == "7"
    editor.undo()
    editor.undo()
    assert editor.build_error is None
    assert editor.rows()["b"] == "2"
    assert editor.binary == _h("01 02")


def test_unchanged_value_keeps_redo() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte, "b" / cs.Byte), _h("01 02"))
    editor.edit("a", 5)
    editor.undo()
    editor.edit("b", 2)
    assert editor.model.command_processor.can_redo() is True


def test_nested_undo_is_deferred() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte), _h("01"))
    editor.edit("a", 2)
    editor.edit("a", 3)

    nested = [editor.undo]
    editor.on_root_obj_changed.append(lambda _: nested.pop()() if nested else None)
    editor.undo()
    assert editor.binary == _h("01")
    editor.redo()
    editor.redo()
    assert editor.binary == _h("03")


def test_position_dependent_values_are_unchanged() -> None:
    inner = cs.Struct("x" / cs.Byte, "pos" / cs.Tell, cs.Padding(lambda ctx: -ctx.pos % 4), "v" / cs.Int16ub)
    construct = cs.Struct("a" / cs.Byte, "block" / cs.Prefixed(cs.Byte, inner), "tail" / cs.Byte)
    editor = _Editor(construct, construct.build({"a": 1, "block": {"x": 5, "pos": 1, "v": 0x1234}, "tail": 0x77}))
    expected = include_metadata(construct).parse(editor.binary)
    expected.tail = 0x78
    editor.edit("tail", 0x78)
    assert editor.binary == include_metadata(construct).build(expected)


class _ChecksumStruct(cst.DataclassStruct[t.Any]):
    def _build(self, obj: t.Any, stream: t.Any, context: t.Any, path: t.Any) -> t.Any:
        super()._build(obj, stream, context, path)
        stream.write(bytes([sum(getattr(obj, f.name) for f in dataclasses.fields(obj)) & 0xFF]))
        return obj

    def _parse(self, stream: t.Any, context: t.Any, path: t.Any) -> t.Any:
        obj = super()._parse(stream, context, path)
        stream.read(1)
        return obj


@dataclasses.dataclass
class _TwoBytes(cst.DataclassMixin):
    a: int = cst.csfield(cs.Byte)
    b: int = cst.csfield(cs.Byte)


def test_customized_dataclass_struct() -> None:
    editor = _Editor(cs.Struct("x" / _ChecksumStruct(_TwoBytes), "rest" / cs.GreedyBytes), _h("01 02 03 09080706"))
    editor.edit("x.a", 5)
    assert editor.binary == _h("05 02 07 09080706")

    payload = cs.Switch(this.s, {0: cs.Byte, 1: _ChecksumStruct(_TwoBytes)})
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload, "tail" / cs.Byte), _h("00 2a 77"))
    editor.edit("s", 1)
    assert editor.binary == _h("01 0000 00 77")


def test_conditions_that_differ_between_parsing_and_building() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte, "chk" / cs.If(this._building, cs.Check(this.a < 10)), "b" / cs.Byte), _h("01 02"))
    editor.edit("a", 5)
    assert editor.binary == _h("05 02")

    body = cs.Struct("kind" / cs.Byte, "val" / cs.Switch(this.kind, {0: cs.Byte, 1: cs.Int16ub}))
    length = cs.Rebuild(cs.Byte, lambda ctx: len(ctx._subcons.body.build(ctx.body)))
    editor = _Editor(cs.Struct("len" / length, "body" / body), _h("02 00 05"))
    editor.edit("body.kind", 1)
    assert editor.binary == _h("03 01 0005")


def test_changed_contextkw_does_not_switch() -> None:
    payload = cs.IfThenElse(this._params.wide, cs.Struct("a" / cs.Int16ub), cs.Struct("b" / cs.Byte))
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 1234"), wide=True)
    editor.contextkw = {"wide": False}
    editor.edit("s", 1)
    assert editor.build_error is not None
    assert editor.binary == _h("00 1234")


# Switched branches must not change other data ################################
@pytest.mark.parametrize(
    "construct, binary, path, value, expected",
    [
        pytest.param(
            cs.Struct(
                "type" / cs.Byte,
                "len" / cs.Rebuild(cs.Byte, cs.len_(this.addr)),
                "addr" / cs.Switch(this.type, {4: cs.Bytes(4), 6: cs.Bytes(16)}),
                "tail" / cs.Byte,
            ),
            "04 04 01020304 55",
            "type",
            6,
            "06 10" + "00" * 16 + "55",
            id="length in front of the conditional",
        ),
        pytest.param(
            cs.Struct("flag" / cs.Byte, "p" / cs.If(this.flag == 1, cs.PrefixedArray(cs.Byte, cs.Int16ub)), "t" / cs.Byte),
            "00 77",
            "flag",
            1,
            "01 00 77",
            id="PrefixedArray",
        ),
        pytest.param(
            cs.Struct(
                "type" / cs.Byte,
                "sub" / cs.If(this.type == 1, cs.Byte),
                "ext" / cs.If(this.sub == 5, cs.Int16ub),
                "body" / cs.Switch(this.type, {1: cs.Struct("a" / cs.Byte), 2: cs.Struct("b" / cs.Int16ub)}),
                "tail" / cs.Int16ub,
            ),
            "01 05 1234 2a beef",
            "type",
            2,
            "02 0000 beef",
            id="chained conditions",
        ),
        pytest.param(
            cs.Struct(
                "t" / cs.Byte,
                "p" / cs.Switch(this.t, {0: cs.Struct("a" / cs.Byte), 1: cs.PrefixedArray(cs.Byte, cs.PascalString(cs.Byte, "utf8"))}),
                "tail" / cs.Byte,
            ),
            "00 2a 77",
            "t",
            1,
            "01 00 77",
            id="struct is not misinterpreted as list",
        ),
        pytest.param(
            cs.Struct(
                "s" / cs.Byte,
                "hdr" / cs.IfThenElse(this.s == 0, cst.DataclassStruct(_Ping), cst.DataclassStruct(_TwoBytes)),
                "ext" / cs.If(lambda ctx: isinstance(ctx.hdr, _TwoBytes), cs.Int32ub),
                "data" / cs.GreedyBytes,
            ),
            "00 00 aabbccddeeff",
            "s",
            1,
            "01 0000 00000000 aabbccddeeff",
            id="condition uses the new dataclass",
        ),
        pytest.param(
            cs.Struct(
                "s" / cs.Byte,
                "p" / cs.IfThenElse(this.s == 0, cs.Byte, cs.Select(cs.Struct("a" / cs.Int16ub), cs.GreedyBytes)),
            ),
            "00 2a",
            "s",
            1,
            "01 0000",
            id="Select in new branch",
        ),
        pytest.param(
            cs.Struct("s" / cs.Byte, "p" / cs.If(this.s == 1, cs.Optional(cs.Struct("k" / cs.Byte))), "t" / cs.Byte),
            "00 77",
            "s",
            1,
            "01 00 77",
            id="Optional in new branch",
        ),
    ],
)
def test_switch_result(construct: t.Any, binary: str, path: str, value: t.Any, expected: str) -> None:
    editor = _Editor(construct, _h(binary))
    editor.edit(path, value)
    assert editor.build_error is None
    assert editor.binary == _h(expected)
    editor.undo()
    assert editor.binary == _h(binary)
    editor.redo()
    assert editor.binary == _h(expected)


_ADDR = cs.Switch(this.type, {4: cs.Bytes(4), 6: cs.Bytes(16)})
_PAYLOAD_N = cs.Switch(this.o.n, {0: cs.Struct("a" / cs.Byte), 1: cs.Struct("b" / cs.Int16ub)})


@pytest.mark.parametrize(
    "construct, binary, path, value, expected",
    [
        pytest.param(
            cs.Struct(
                "hdr" / cs.Byte,
                "sel" / cs.Computed(this.hdr),
                "items" / cs.Array(2, cs.IfThenElse(lambda ctx: ctx._index == ctx.sel, cs.Byte, cs.Int16ub)),
            ),
            "00 aa 00bb",
            "hdr",
            1,
            "01 00aa bb",
            id="elements swap their branches",
        ),
        pytest.param(
            cs.Struct("o" / cs.Optional(cs.Struct("s" / cs.Byte, "n" / cs.Computed(this.s * 1))), "p" / _PAYLOAD_N, "t" / cs.Byte),
            "00 2a 77",
            "o.s",
            1,
            "01 0000 77",
            id="Computed in Optional",
        ),
        pytest.param(
            cs.Struct(
                "type" / cs.Byte,
                "len" / cs.Rebuild(cs.Byte, cs.len_(this.addr)),
                "addr" / _ADDR,
                "o" / cs.Struct("m" / cs.Byte, cs.StopIf(this.m == 0)),
            ),
            "04 04 01020304 00",
            "type",
            6,
            "06 10" + "00" * 16 + "00",
            id="length with StopIf",
        ),
        pytest.param(
            cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, cs.Float64b, cs.Float32b)),
            "00" + cs.Float64b.build(0.1).hex(),
            "s",
            1,
            "01" + cs.Float32b.build(0.1).hex(),
            id="lower float precision",
        ),
        pytest.param(
            cs.Struct(
                "has" / cs.Byte,
                "n" / cs.Rebuild(cs.Byte, lambda ctx: len(ctx.d) if ctx.has else 0),
                "d" / cs.If(this.has, cs.Array(this.n, cs.Byte)),
                "t" / cs.Byte,
            ),
            "00 00 77",
            "has",
            1,
            "01 00 77",
            id="Rebuild uses the new branch",
        ),
        pytest.param(
            cs.Struct(
                "s" / cs.Byte,
                "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), cs.Optional(cs.Struct("k" / cs.Byte))),
                "t" / cs.Byte,
            ),
            "00 2a 77",
            "s",
            1,
            "01 00 77",
            id="Optional in new branch, data in old branch",
        ),
        pytest.param(
            cs.Struct(
                "s" / cs.Byte,
                "p" / cs.If(this.s == 1, cs.Struct("k" / cs.Optional(cs.Byte), "x" / cs.If(this.k == 0, cs.Byte))),
                "tail" / cs.Byte,
            ),
            "00 77",
            "s",
            1,
            "01 00 00 77",
            id="new branch refers to its own Optional",
        ),
    ],
)
def test_switch_result_with_dependencies(construct: t.Any, binary: str, path: str, value: t.Any, expected: str) -> None:
    test_switch_result(construct, binary, path, value, expected)


def _two_branches(old: t.Any, new: t.Any) -> t.Any:
    return cs.Struct("s" / cs.Byte, "p" / cs.Switch(this.s, {0: old, 1: new}), "t" / cs.Byte)


_ID_DATA = cs.Struct("id" / cs.Int16ub, "data" / cs.Bytes(2))


@pytest.mark.parametrize(
    "construct, binary, path, value, expected",
    [
        pytest.param(
            _two_branches(_ID_DATA, cs.Struct("id" / cs.Int16ub, "data" / cs.Bytes(2), extra)),
            "00 1234 aabb 77",
            "s",
            1,
            f"01 1234 aabb {extra_binary} 77",
            id=f"additional field {extra.name}",
        )
        for extra, extra_binary in [
            ("computed" / cs.Computed(2), ""),
            ("const" / cs.Const(b"X"), "58"),
            ("default" / cs.Default(cs.Byte, 5), "05"),
            ("rebuild" / cs.Rebuild(cs.Byte, cs.len_(this.data)), "02"),
            ("tell" / cs.Tell, ""),
            ("padding" / cs.Padding(1), "00"),
        ]
    ]
    + [
        pytest.param(
            _two_branches(cs.Struct("v" / cs.Byte), cs.Struct("v" / enum)), "00 01 77", "s", 1, "01 01 77", id=type(enum).__name__
        )
        for enum in (cs.Enum(cs.Byte, X=1, Y=2), cs.FlagsEnum(cs.Byte, A=1, B=2))
    ]
    + [
        pytest.param(
            cs.Struct("raw" / cs.Pointer(0, cs.Byte), "s" / cs.Byte, "p" / cs.Switch(this.s, {0: _ID_DATA, 1: _ID_DATA})),
            "00 1234 aabb",
            "s",
            1,
            "01 1234 aabb",
            id="Pointer to the selector",
        ),
        pytest.param(
            cs.Struct(
                "s" / cs.Byte,
                "crc" / cs.Rebuild(cs.Pointer(6, cs.Byte), lambda ctx: 7),
                "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Int16ub), cs.Struct("b" / cs.Int8ub, "c" / cs.Int8ub)),
                "t" / cs.Byte,
                "gap" / cs.Bytes(2),
                "end" / cs.Byte,
            ),
            "00 1234 55 0000 07",
            "s",
            1,
            "01 0000 55 0000 07",
            id="Rebuild of a Pointer",
        ),
    ],
)
def test_switch_result_keeps_data(construct: t.Any, binary: str, path: str, value: t.Any, expected: str) -> None:
    test_switch_result(construct, binary, path, value, expected)


def test_set_selector_to_default() -> None:
    payload = cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Int16ub))
    editor = _Editor(cs.Struct("s" / cs.Default(cs.Byte, 1), "p" / payload), _h("00 2a"))
    editor.set_entry_to_default(editor.entry("s"))
    assert editor.build_error is None
    assert editor.binary == _h("01 0000")


def test_switch_with_random_values() -> None:
    counter = iter(range(256))
    payload = cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Int16ub))
    construct = cs.Struct("s" / cs.Byte, "nonce" / cs.Rebuild(cs.Byte, lambda ctx: next(counter)), "p" / payload)
    editor = _Editor(construct, _h("00 00 2a"))
    editor.edit("s", 1)
    assert editor.build_error is None
    assert editor.binary[0] == 1
    assert editor.binary[2:] == _h("0000")


@pytest.mark.parametrize("payload", [cs.Array(this.n, cs.Byte), cs.Bytes(this.n)])
def test_huge_default_is_refused(payload: t.Any) -> None:
    editor = _Editor(cs.Struct("n" / cs.Int32ub, "s" / cs.Byte, "p" / cs.If(this.s == 1, payload)), _h("ffffffff 00"))
    editor.edit("s", 1)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("ffffffff 00")


def test_deferred_actions_are_executed_after_an_error() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte), _h("01"))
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
    assert editor.binary == _h("01")


def test_modified_context_does_not_switch() -> None:
    class Config:
        wide = True

    config = Config()
    payload = cs.IfThenElse(lambda ctx: ctx._params.cfg.wide, cs.Struct("a" / cs.Int16ub), cs.Struct("b" / cs.Byte))
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 1234"), cfg=config)
    config.wide = False
    editor.edit("s", 1)
    assert editor.build_error is not None
    assert editor.binary == _h("00 1234")


def test_changed_context_clears_history() -> None:
    construct = cs.Struct("a" / cs.Byte, "crc" / cs.If(this._params.crc, cs.Byte), "b" / cs.Byte)
    editor = _Editor(construct, _h("01 cc 02"), crc=True)
    editor.contextkw = {"crc": False}
    editor.edit("a", 5)
    assert editor.binary == _h("05 02")
    assert editor.model.command_processor.can_undo() is False


def test_condition_is_evaluated_once() -> None:
    payload = cs.IfThenElse(lambda ctx: ctx._io.read(1) == b"\x01", cs.Byte, cs.Int16ub)
    construct = cs.Struct("s" / cs.Byte, "p" / payload, "t" / cs.Byte)
    editor = _Editor(construct, _h("00 01 05 06 07"))
    assert editor.rows() == {"": "", "s": "0", "p": "5", "t": "6"}


def test_set_to_default() -> None:
    editor = _Editor(cs.Struct("a" / cs.Byte, "b" / cs.Default(cs.Byte, 9)), _h("01 02"))
    editor.edit("a", 5)
    editor.set_entry_to_default(editor.entry("b"))
    assert editor.binary == _h("05 09")
    editor.edit("a", 6)
    editor.undo()
    assert editor.binary == _h("05 09")
    editor.undo()
    assert editor.binary == _h("05 02")


def test_switching_many_conditionals_is_fast() -> None:
    items = cs.Array(16000, cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Bytes(16)), cs.Struct("b" / cs.Bytes(16))))
    editor = _Editor(cs.Struct("s" / cs.Byte, "r" / items), bytes(1 + 16000 * 16))
    editor.model.set_value(1, editor.entry("s"), ConstructEditorColumn.Value)
    start = time.perf_counter()
    binary = editor._build_and_check({}).binary  # pyright: ignore[reportPrivateUsage]
    assert binary == b"\x01" + bytes(16000 * 16)
    assert time.perf_counter() - start < 20


def test_switch_does_not_overwrite_other_records() -> None:
    record = cs.Struct(
        "off" / cs.Byte,
        "type" / cs.Byte,
        "data" / cs.Pointer(this.off, cs.Switch(this.type, {0: cs.Struct("a" / cs.Byte), 1: cs.Struct("b" / cs.Int32ub)})),
    )
    construct = cs.Struct("raw" / cs.Bytes(8), "recs" / cs.PrefixedArray(cs.Byte, record))
    editor = _Editor(construct, _h("1122334455667788 02 0300 0200"))
    editor.edit("recs.[1].type", 1)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("1122334455667788 02 0300 0200")


def test_switch_behind_a_gap() -> None:
    payload = cs.Switch(this.type, {0: cs.Struct("a" / cs.Byte), 1: cs.Struct("b" / cs.Int16ub)})
    editor = _Editor(cs.Struct("type" / cs.Byte, "p" / cs.Pointer(4, payload)), _h("00 000000 2a"))
    editor.edit("type", 1)
    assert editor.build_error is None
    assert editor.binary == _h("01 000000 0000")


def test_switch_in_optional_does_not_delete_the_part() -> None:
    part = cs.Struct("s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, cs.Struct("a" / cs.Byte), cs.Struct("b" / cs.Int16ub)))
    editor = _Editor(cs.Struct("h" / cs.Byte, "o" / cs.Optional(part)), _h("07 00 2a"))
    editor.edit("o.s", 1)
    assert editor.build_error is None
    assert editor.binary == _h("07 01 0000")


def test_peek_below_conditional() -> None:
    construct = cs.Struct(
        "tag" / cs.If(True, cs.Peek(cs.Byte)),
        "msg" / cs.Switch(this.tag, {1: cs.Struct("tag" / cs.Byte, "a" / cs.Byte)}),
    )
    editor = _Editor(construct, _h("01 2a"))
    editor.edit("tag", 9)
    assert isinstance(editor.build_error, BranchSwitchError)
    assert editor.binary == _h("01 2a")


def test_refused_peek_does_not_block_later_edits() -> None:
    message = cs.Struct("tag" / cs.Byte, "s" / cs.Byte, "p" / cs.IfThenElse(this.s == 0, cs.Byte, cs.Struct("b" / cs.Byte)))
    editor = _Editor(cs.Struct("tag" / cs.Peek(cs.Byte), "msg" / cs.If(this.tag == 1, message)), _h("01 00 2a"))
    editor.edit("tag", 5)
    assert editor.build_error is not None
    editor.edit("tag", 1)
    editor.edit("msg.s", 1)
    assert editor.build_error is None
    assert editor.binary == _h("01 01 00")


def test_enum_kept_in_other_branch() -> None:
    class Color(cst.EnumBase):
        Red = 1
        Blue = 2

    payload = cs.IfThenElse(this.s == 0, cst.TEnum(cs.Byte, Color), cs.VarInt)
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / payload), _h("00 02"))
    editor.edit("s", 1)
    first = editor.binary
    editor.undo()
    assert editor.binary == _h("00 02")
    editor.redo()
    assert editor.binary == first


def test_selector_in_header_with_undo_and_redo() -> None:
    switch = cs.Switch(this.header.k, {0: cs.Struct("na" / cs.Byte), 1: cs.Struct("nb" / cs.Int16ub)})
    editor = _Editor(cs.Struct("header" / cs.Struct("k" / cs.Byte), "p" / switch), _h("00 2a"))
    editor.edit("header.k", 1)
    editor.undo()
    editor.redo()
    assert editor.build_error is None
    assert editor.binary == _h("01 0000")


def test_switching_many_records_is_fast() -> None:
    items = cs.Array(20000, cs.Struct("a" / cs.Bytes(16)))
    editor = _Editor(cs.Struct("s" / cs.Byte, "p" / cs.If(this.s == 1, items)), _h("00"))
    editor.model.set_value(1, editor.entry("s"), ConstructEditorColumn.Value)
    start = time.perf_counter()
    binary = editor._build_and_check({}).binary  # pyright: ignore[reportPrivateUsage]
    assert binary == b"\x01" + bytes(20000 * 16)
    assert time.perf_counter() - start < 20


def _iter_gallery() -> t.Iterator[t.Any]:
    import importlib
    import pkgutil

    import construct_editor.gallery as gallery

    for info in pkgutil.iter_modules(gallery.__path__):
        module = importlib.import_module(f"{gallery.__name__}.{info.name}")
        for name, binary in module.gallery_item.example_binarys.items():
            yield pytest.param(module.gallery_item, binary, id=f"{info.name}-{name}")


@pytest.mark.parametrize("item, binary", list(_iter_gallery()))
def test_gallery_build_is_unchanged(item: t.Any, binary: bytes) -> None:
    """Building without any change has the same result as with the original construct."""

    def run(func: t.Callable[[], bytes]) -> bytes | None:
        try:
            return func()
        except Exception:
            return None

    contextkw = item.contextkw or {}
    original = run(lambda: item.construct.build(item.construct.parse(binary, **contextkw), **contextkw))

    construct = include_metadata("root" / item.construct)
    assert run(lambda: construct.build(construct.parse(binary, **contextkw), **contextkw)) == original
