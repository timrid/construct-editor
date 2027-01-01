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

    def do(self) -> bool:
        self.entry.obj = self.new_value
        self.entry.model.on_value_changed(self.entry)
        return True

    def undo(self) -> bool:
        self.entry.obj = self.old_value
        self.entry.model.on_value_changed(self.entry)
        return True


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

        # All entries that got visible since the last call of `reset_visible_rows`
        self._shown_entries: t.List[EntryConstruct] = []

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
            if not subentry.visible_row:
                subentry.visible_row = True
                self._shown_entries.append(subentry)
        return children

    def reset_visible_rows(self) -> None:
        """
        Mark all rows below the root as not visible.

        This has to be called by the view right before it rebuilds its rows.
        `get_children` then marks the rows that are really shown. Otherwise
        entries would stay visible, although they are not part of the view
        anymore (eg. the previous branch of an `IfThenElse`).
        """
        for entry in self._shown_entries:
            entry.visible_row = False
        self._shown_entries.clear()

    def is_active(self, entry: EntryConstruct) -> bool:
        """
        Check if an entry is part of the current data. This is not the case eg.
        for entries in the inactive branch of an `IfThenElse`.
        """
        from construct_editor.core.entries import EntryIfThenElse, EntrySelect, EntrySwitch

        try:
            child = entry
            parent = entry.parent
            while parent is not None:
                if isinstance(parent, (EntryIfThenElse, EntrySwitch, EntrySelect)):
                    active_child = parent.get_active_subentry()
                    if (active_child is not None) and (active_child is not child):
                        return False
                child, parent = parent, parent.parent
            entry.obj
        except Exception:
            return False
        return True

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
