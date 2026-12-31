"""Tests for the rows of conditional entries (IfThenElse and Switch) in the model."""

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


def _make_model(conditional_type: str) -> tuple[_Model, cs.Construct[t.Any, t.Any]]:
    construct = include_metadata(_make_construct(conditional_type))
    model = _Model()
    model.root_entry = create_entry_from_construct(model, None, construct, "root", "")
    return model, construct


def _get_conditional_entry(model: _Model) -> EntryConstruct:
    root_entry = model.get_children(None)[0]
    return model.get_children(root_entry)[1]


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_all_branches_are_listed_without_data(conditional_type: str) -> None:
    model, _ = _make_model(conditional_type)
    conditional_entry = _get_conditional_entry(model)

    # the structure can be viewed without any binary data
    branches = model.get_children(conditional_entry)
    rows = [row.name for branch in branches for row in model.get_children(branch)]
    assert rows == ["nested_a", "nested_b"]


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_parent_skips_branch_that_was_only_shown_without_data(conditional_type: str) -> None:
    model, construct = _make_model(conditional_type)
    conditional_entry = _get_conditional_entry(model)
    branch_a = model.get_children(conditional_entry)[0]
    assert branch_a.visible_row is True

    model.root_obj = construct.parse(b"\x00\x2a")
    model.reset_visible_rows()
    conditional_entry = _get_conditional_entry(model)
    nested_a = model.get_children(conditional_entry)[0]

    assert nested_a.name == "nested_a"
    assert branch_a.visible_row is False
    assert model.get_parent(nested_a) is conditional_entry


@pytest.mark.parametrize("conditional_type", ["if_then_else", "switch"])
def test_reset_clears_rows_of_the_previous_branch(conditional_type: str) -> None:
    model, construct = _make_model(conditional_type)
    model.root_obj = construct.parse(b"\x00\x2a")
    conditional_entry = _get_conditional_entry(model)
    nested_a = model.get_children(conditional_entry)[0]
    leaf_a = model.get_children(nested_a)[0]

    # Querying children must not hide rows, that are still displayed
    model.root_obj = construct.parse(b"\x01\x2a")
    model.get_children(conditional_entry)
    assert nested_a.visible_row is True
    assert leaf_a.visible_row is True

    model.reset_visible_rows()
    nested_b = model.get_children(_get_conditional_entry(model))[0]
    leaf_b = model.get_children(nested_b)[0]
    assert nested_a.visible_row is False
    assert leaf_a.visible_row is False
    assert model.get_parent(leaf_b) is nested_b
    assert model.get_parent(nested_b) is conditional_entry


def test_reset_keeps_root_row_visible() -> None:
    model, _ = _make_model("switch")
    root_entry = model.get_children(None)[0]

    model.reset_visible_rows()

    assert root_entry.visible_row is True
