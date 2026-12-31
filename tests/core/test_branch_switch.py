"""Tests for editing values that switch the active branch of an `IfThenElse` or `Switch`."""

from __future__ import annotations

import dataclasses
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
            pass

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
    assert editor.undo() is False

    editor.redo()
    editor.redo()
    editor.redo()
    assert editor.binary == _h("02 0005")
    assert editor.redo() is False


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
    assert editor.construct.build(root_obj) == _h("01")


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

    from construct_editor.core.preprocessor import include_metadata

    construct = include_metadata("root" / item.construct)
    assert run(lambda: construct.build(construct.parse(binary, **contextkw), **contextkw)) == original
