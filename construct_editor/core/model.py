from __future__ import annotations

import abc
import dataclasses
import enum
import typing as t

import construct as cs

from construct_editor.core.commands import Command, CommandProcessor
from construct_editor.core.integer_format import IntegerFormat
from construct_editor.core.preprocessor import GuiMetaData, add_gui_metadata, get_gui_metadata, iter_gui_metadata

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

        self._root_version: int | None = None
        self._state_before: ModelState | None = None

    def do(self) -> bool:
        model = self.entry.model
        self._root_version = model.root_version
        self._state_before = model.get_state()
        model.change_obj(self.entry, self.new_value)
        model.on_value_changed(self.entry)
        return True

    def undo(self) -> bool:
        model = self.entry.model
        if self._state_before is None:
            return False

        if model.root_version == self._root_version:
            self.entry.obj = self.old_value
            model.pending_changes = self._state_before.pending_changes
        elif not model.restore_state(self._state_before):
            return False
        model.on_value_changed(self.entry)
        return True


@dataclasses.dataclass(frozen=True)
class ModelState:
    """
    State of the data in the model.

    After each successful build the binary is parsed again, which creates a new
    root object. So the binary is saved, from which the root object can be
    restored without any loss.
    """

    binary: bytes | None
    pending_changes: t.Tuple[t.Tuple[EntryConstruct, t.Any], ...]


def _is_peeked(entry: EntryConstruct | None) -> bool:
    """Check if the object of the entry or one of its parents was parsed with `cs.Peek`"""
    while entry is not None:
        if any(isinstance(m["construct"], cs.Peek) for m in iter_gui_metadata(entry.obj)):
            return True
        entry = entry.parent
    return False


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
        self._root_obj: t.Any | None = None

        # Changes with every new root object
        self.root_version = 0

        # Binary from which the root object was parsed and all changes since then
        self.binary: bytes | None = None
        self.pending_changes: t.Tuple[t.Tuple[EntryConstruct, t.Any], ...] = ()

        # GUI metadata of all values that were changed since the last parsing
        self.edited_metadata: t.List[GuiMetaData] = []

        # Function to parse a binary to a new root object
        self.parse_binary: t.Callable[[bytes], t.Any] | None = None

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

    @property
    def root_obj(self) -> t.Any | None:
        """
        Root object that is displayed.
        """
        return self._root_obj

    @root_obj.setter
    def root_obj(self, root_obj: t.Any | None) -> None:
        self.set_root_obj(root_obj, None)

    def set_root_obj(self, root_obj: t.Any | None, binary: bytes | None) -> None:
        """
        Set a new root object and the binary from which it was parsed.
        """
        self._root_obj = root_obj
        self.root_version += 1
        self.binary = binary
        self.pending_changes = ()
        self.edited_metadata = []

    def change_obj(self, entry: EntryConstruct, value: t.Any) -> None:
        """
        Change the object of an entry.
        """
        metadata = get_gui_metadata(entry.obj)
        if metadata is not None:
            self.edited_metadata.append(metadata)
        entry.obj = value
        self.pending_changes = (*self.pending_changes, (entry, value))

    def set_to_default(self, entry: EntryConstruct) -> None:
        """
        Remove the object of an entry, so that the default value is used by the next build.
        """
        self.command_processor.submit(ChangeValueCmd(entry, entry.obj, None))

    def get_state(self) -> ModelState:
        return ModelState(self.binary, self.pending_changes)

    def restore_state(self, state: ModelState) -> bool:
        """
        Restore the data of a previous state. Returns False if this is not possible.
        """
        if state.binary is None or self.parse_binary is None:
            return False
        self.set_root_obj(self.parse_binary(state.binary), state.binary)
        for entry, value in state.pending_changes:
            self.change_obj(entry, value)
        return True

    def has_lost_changes(self, new_root_obj: t.Any) -> bool:
        """
        Check if a pending change is missing in the root object that was parsed
        after building. This is only possible for values that are not written
        to the binary data on their own (`cs.Peek`).
        """
        for entry, _ in self.pending_changes:
            try:
                if _is_peeked(entry) and entry.get_obj_from(new_root_obj) != entry.obj:
                    return True
            except Exception:
                continue  # the entry is not part of the data anymore
        return False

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

        # Nothing to do, if the value was only opened and closed again. Floats and
        # mutable objects are excluded, because they cannot be compared reliably.
        if (
            type(new_value) is type(current_value)
            and isinstance(new_value, (int, str, bytes, enum.Enum))
            and new_value == current_value
        ):
            return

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
