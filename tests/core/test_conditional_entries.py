from __future__ import annotations

import typing as t

import construct as cs
import pytest

from construct_editor.core.entries import EntryConstruct, create_entry_from_construct
from construct_editor.core.model import ConstructEditorModel
from construct_editor.core.preprocessor import include_metadata


class _Model(ConstructEditorModel):
    def on_value_changed(self, entry: EntryConstruct) -> None:
        pass


def _make_construct(conditional_type: str) -> cs.Construct[t.Any, t.Any]:
    branch_a = cs.Struct("nested_a" / cs.Struct("a" / cs.Byte))
    branch_b = cs.Struct("nested_b" / cs.Struct("b" / cs.Byte))

    conditional: cs.Construct[t.Any, t.Any]
    if conditional_type == "if_then_else":
        conditional = cs.IfThenElse(lambda ctx: ctx.selector == 0, branch_a, branch_b)
    else:
        conditional = cs.Switch(lambda ctx: ctx.selector, {0: branch_a, 1: branch_b})

    return cs.Struct("selector" / cs.Byte, "payload" / conditional)


def _make_model(
    conditional_type: str,
) -> tuple[_Model, cs.Construct[t.Any, t.Any], cs.Construct[t.Any, t.Any]]:
    construct = _make_construct(conditional_type)
    metadata_construct = include_metadata(construct)
    model = _Model()
    model.root_entry = create_entry_from_construct(
        model, None, metadata_construct, "root", ""
    )
    return model, construct, metadata_construct


def _get_conditional_entry(model: _Model) -> EntryConstruct:
    root_entry = model.root_entry
    assert root_entry is not None
    return model.get_children(root_entry)[1]


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_missing_metadata_hides_children_and_preserves_display(
    conditional_type: str,
) -> None:
    model, construct, _ = _make_model(conditional_type)
    model.root_obj = construct.parse(b"\x00\x2a")
    conditional_entry = _get_conditional_entry(model)

    assert model.get_children(conditional_entry) == []
    assert conditional_entry.typ_str == (
        "IfThenElse" if conditional_type == "if_then_else" else "Switch"
    )
    assert conditional_entry.obj_str == ""


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_branch_changes_clear_inactive_visible_rows(
    conditional_type: str,
) -> None:
    model, construct, metadata_construct = _make_model(conditional_type)
    model.root_obj = metadata_construct.parse(b"\x00\x2a")
    conditional_entry = _get_conditional_entry(model)

    branch_a_row = model.get_children(conditional_entry)[0]
    assert branch_a_row.name == "nested_a"
    assert branch_a_row.visible_row is True
    assert model.get_parent(branch_a_row) is conditional_entry
    branch_a_leaf = model.get_children(branch_a_row)[0]
    assert branch_a_leaf.name == "a"

    model.root_obj = metadata_construct.parse(b"\x01\x2a")
    branch_b_row = model.get_children(conditional_entry)[0]
    assert branch_b_row.name == "nested_b"
    branch_b_leaf = model.get_children(branch_b_row)[0]
    assert branch_a_row.visible_row is False
    assert branch_a_leaf.visible_row is False
    assert branch_b_row.visible_row is True
    assert branch_b_leaf.visible_row is True
    assert model.get_parent(branch_b_leaf) is branch_b_row
    assert model.get_parent(branch_b_row) is conditional_entry

    model.root_obj = construct.parse(b"\x01\x2a")
    assert model.get_children(conditional_entry) == []
    assert branch_a_row.visible_row is False
    assert branch_a_leaf.visible_row is False
    assert branch_b_row.visible_row is False
    assert branch_b_leaf.visible_row is False

    model.root_obj = metadata_construct.parse(b"\x00\x2a")
    assert model.get_children(conditional_entry)[0] is branch_a_row
    assert model.get_children(branch_a_row)[0] is branch_a_leaf
    assert branch_a_row.visible_row is True
    assert branch_a_leaf.visible_row is True
    assert branch_b_row.visible_row is False
    assert model.get_parent(branch_a_row) is conditional_entry
