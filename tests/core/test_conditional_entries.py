from __future__ import annotations

import typing as t

import construct as cs
import pytest

from construct_editor.core.entries import EntryConstruct, create_entry_from_construct
from construct_editor.core.model import ConstructEditorColumn, ConstructEditorModel
from construct_editor.core.preprocessor import include_metadata


class _Model(ConstructEditorModel):
    def on_value_changed(self, entry: EntryConstruct) -> None:
        pass


def _make_grouped_model(
    conditional_type: str, sized_else_branch: bool = True
) -> tuple[_Model, cs.Construct[t.Any, t.Any]]:
    """selector 0 and 1 select the first branch, selector 2 and 3 the second."""
    branch_a = cs.Struct("a" / cs.Byte)
    branch_b = cs.Struct("b" / (cs.Byte if sized_else_branch else cs.GreedyBytes))

    conditional: cs.Construct[t.Any, t.Any]
    if conditional_type == "if_then_else":
        conditional = cs.IfThenElse(lambda ctx: ctx.selector < 2, branch_a, branch_b)
    else:
        conditional = cs.Switch(lambda ctx: ctx.selector // 2, {0: branch_a, 1: branch_b})

    metadata_construct = include_metadata(cs.Struct("selector" / cs.Byte, "payload" / conditional))
    model = _Model()
    model.root_entry = create_entry_from_construct(model, None, metadata_construct, "root", "")
    model.root_obj = metadata_construct.parse(b"\x00\x2a")
    return model, metadata_construct


def _payload(model: _Model) -> t.Any:
    root_obj: t.Any = model.root_obj
    return root_obj.payload


def _set_selector(model: _Model, value: int) -> None:
    assert model.root_entry is not None
    selector_entry = model.get_children(model.root_entry)[0]
    model.set_value(value, selector_entry, ConstructEditorColumn.Value)


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_changing_selector_replaces_object_of_new_branch(conditional_type: str) -> None:
    model, construct = _make_grouped_model(conditional_type)

    _set_selector(model, 2)
    assert construct.build(model.root_obj) == b"\x02\x00"

    model.command_processor.undo()
    assert construct.build(model.root_obj) == b"\x00\x2a"

    model.command_processor.redo()
    assert construct.build(model.root_obj) == b"\x02\x00"


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_changing_selector_within_same_branch_keeps_object(conditional_type: str) -> None:
    model, construct = _make_grouped_model(conditional_type)
    payload = _payload(model)

    _set_selector(model, 1)

    assert _payload(model) is payload
    assert construct.build(model.root_obj) == b"\x01\x2a"


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_changing_selector_keeps_object_if_new_branch_has_no_size(conditional_type: str) -> None:
    model, _ = _make_grouped_model(conditional_type, sized_else_branch=False)
    payload = _payload(model)

    _set_selector(model, 2)

    assert _payload(model) is payload
