from __future__ import annotations

import abc
import enum
import typing as t

from construct_editor.core.commands import Command, CommandProcessor
from construct_editor.core.integer_format import IntegerFormat
from construct_editor.core.preprocessor import add_gui_metadata, get_gui_metadata

if t.TYPE_CHECKING:
    from construct_editor.core.entries import EntryConstruct


class ConstructEditorColumn(enum.IntEnum):
    Name = 0
    Type = 1
    Value = 2


class ChangeValueCmd(Command):
    def __init__(
        self, entry: EntryConstruct, old_value: t.Any, new_value: t.Any
    ) -> None:
        super().__init__(True, f"Value '{entry.path[-1]}' changed")
        self.entry = entry
        self.old_value = old_value
        self.new_value = new_value

        # Objects of conditional entries (IfThenElse/Switch) that were replaced
        # because the change switched their active branch. Needed for undo.
        self._replaced_objs: t.List[t.Tuple[EntryConstruct, t.Any]] = []

    def do(self) -> bool:
        self._set_value(self.new_value, undo=False)
        self.entry.model.on_value_changed(self.entry)
        return True

    def undo(self) -> bool:
        self._set_value(self.old_value, undo=True)
        self.entry.model.on_value_changed(self.entry)
        return True

    def _set_value(self, value: t.Any, *, undo: bool) -> None:
        conditionals = self._get_conditional_siblings()
        old_branches = [c._get_subentry() for c in conditionals]

        self._sync_context(value)
        self.entry.obj = value

        if undo:
            replaced_objs, self._replaced_objs = self._replaced_objs, []
            for conditional, obj in replaced_objs:
                conditional.obj = obj
            return

        # The active branch of a conditional entry may depend on the changed
        # value. Then the object of the old branch cannot be built any more,
        # so it is replaced by a zeroed object of the new branch.
        for conditional, old_branch in zip(conditionals, old_branches):
            new_branch = conditional._get_subentry()
            if old_branch is None or new_branch is None or old_branch is new_branch:
                continue

            old_obj = conditional.obj
            new_obj = _create_zero_obj(new_branch, old_obj)
            if new_obj is None:
                continue
            self._replaced_objs.append((conditional, old_obj))
            conditional.obj = new_obj

    def _get_conditional_siblings(self) -> t.List[t.Any]:
        from construct_editor.core.entries import EntryIfThenElse, EntrySwitch

        parent = self.entry.parent
        siblings = parent.subentries if parent is not None else None
        return [
            e for e in (siblings or []) if isinstance(e, (EntryIfThenElse, EntrySwitch))
        ]

    def _sync_context(self, value: t.Any) -> None:
        """
        The context saved while parsing is used to evaluate conditions. So it
        has to know the changed value, to detect the new active branch.
        """
        from construct_editor.core.path import ListIndexName, NameExcludedFromPath

        metadata = get_gui_metadata(self.entry.obj)
        name = self.entry.name
        if metadata is None or isinstance(name, (ListIndexName, NameExcludedFromPath)):
            return

        context = metadata["context"]
        if name in context:
            context[name] = value


def _create_zero_obj(branch: EntryConstruct, template: t.Any) -> t.Any | None:
    """
    Create a zeroed object for the construct of a branch. Returns None if the
    construct has no fixed size.
    """
    try:
        obj = branch.construct.parse(bytes(branch.construct.sizeof()))
    except Exception:
        return None

    # the conditional entry evaluates its condition with the saved context
    metadata = get_gui_metadata(template)
    if metadata is not None:
        obj = add_gui_metadata(obj, metadata)
    return obj


class ConstructEditorModel:
    """
    This model acts as a bridge between the DataViewCtrl and the dataclasses.
    This model provides these data columns:
        0. Name: string
        1. Type: string
        2. Value: string
    """

    def __init__(self):
        self.root_entry: EntryConstruct | None = None
        self.root_obj: t.Any | None = None

        # Modelwide flag, if hidden entries should be shown (hidden means starting with an underscore)
        self.hide_protected = True

        # Modelwide format of integer values
        self.integer_format = IntegerFormat.Dec

        # List with all entries that have the list view enabled
        self.list_viewed_entries: t.List[EntryConstruct] = []

        self.command_processor = CommandProcessor(max_commands=10)

    @abc.abstractmethod
    def on_value_changed(self, entry: EntryConstruct):
        """Implement this in the derived class"""
        ...

    def get_children(
        self, entry: EntryConstruct | None
    ) -> t.List[EntryConstruct]:
        """
        Get all children of an entry
        """
        # no root entry set
        if self.root_entry is None:
            return []

        # root entry is requested
        if entry is None:
            self.root_entry.visible_row = True
            return [self.root_entry]

        if entry.subentries is None:
            return []

        children = []
        for subentry in entry.subentries:
            name = subentry.name

            if self.hide_protected and (name.startswith("_") or name == ""):
                subentry.visible_row = False
                continue

            children.append(subentry)
            subentry.visible_row = True
        return children

    def is_container(self, entry: EntryConstruct) -> bool:
        """
        Check if an entry is a container (contains children)
        """
        return entry.subentries is not None

    def get_parent(
        self, entry: EntryConstruct | None
    ) -> EntryConstruct | None:
        """
        Get the parent of an entry
        """
        # root entry has no parent
        if entry is None:
            return None

        # get the visible row entry of this entry
        visible_row_entry = entry.get_visible_row_entry()
        if visible_row_entry is None:
            return None

        # get the parent of the visible row entry
        parent = visible_row_entry.parent
        if parent is None:
            return None

        # get the visible row entry of the parent
        return parent.get_visible_row_entry()

    def get_value(self, entry: EntryConstruct, column: int):
        """
        Return the value to be displayed for this entry in a specific column.
        """
        if column == ConstructEditorColumn.Name:
            return entry.name
        if column == ConstructEditorColumn.Type:
            return entry.typ_str
        if column == ConstructEditorColumn.Value:
            return entry

        # other columns are unused except for list_viewed_entries
        if (entry.parent is None) or (entry.parent not in self.list_viewed_entries):
            return ""

        # flatten the hierarchical structure to a list
        column = column - len(ConstructEditorColumn)
        flat_subentry_list: t.List[EntryConstruct] = []
        flat_subentry_list = self.create_flat_subentry_list(entry)
        if len(flat_subentry_list) > column:
            return flat_subentry_list[column].obj_str
        else:
            return ""

    def set_value(
        self, new_value: t.Any, entry: EntryConstruct, column: int
    ) -> None:
        """
        Set the value of an entry.
        """
        if column != ConstructEditorColumn.Value:
            raise ValueError(f"{column=} cannot be modified")

        # get the current object
        current_value = entry.obj

        # link the metadata from the current object to the new one
        metadata = get_gui_metadata(current_value)
        if metadata is not None:
            new_value = add_gui_metadata(new_value, metadata)

        cmd = ChangeValueCmd(entry, current_value, new_value)
        self.command_processor.submit(cmd)

    def create_flat_subentry_list(
        self, entry: EntryConstruct
    ) -> t.List[EntryConstruct]:
        """
        Create a flat list with all subentires, recursively.
        """
        flat_subentry_list: t.List[EntryConstruct] = []

        childs = self.get_children(entry)

        if len(childs) == 0:
            # append this entry only when no childs/subentires are available
            flat_subentry_list.append(entry)
            return flat_subentry_list

        # add all childs/subentries recursivly
        for child in childs:
            child_flat_subentry_list = self.create_flat_subentry_list(child)
            flat_subentry_list.extend(child_flat_subentry_list)
        return flat_subentry_list
