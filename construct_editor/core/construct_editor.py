from __future__ import annotations

import abc
import dataclasses
import typing as t

import construct as cs

import construct_editor.core.entries as entries
from construct_editor.core.branch_switch import BranchLog, BranchSwitchError, use_branch_log
from construct_editor.core.callbacks import CallbackList
from construct_editor.core.model import ConstructEditorModel
from construct_editor.core.obj_compare import CompareOptions, is_unchanged
from construct_editor.core.preprocessor import include_metadata


@dataclasses.dataclass
class _ParsedBinary:
    binary: bytes
    root_obj: t.Any
    error: Exception | None
    contextkw: t.Dict[str, t.Any]
    branch_log: BranchLog


class ConstructEditor:
    def __init__(self, construct: cs.Construct[t.Any, t.Any], model: ConstructEditorModel):
        self._model = model
        self._model.parse_binary = self._parse_restored_binary

        # Context and active branches of the last parsing
        self._contextkw: t.Dict[str, t.Any] = {}
        self._parse_log = BranchLog()

        # Actions are not executed nested, because the view may process events
        # (eg. a pressed key) while it is updated.
        self._is_busy = False
        self._deferred_actions: t.List[t.Callable[[], None]] = []

        # The binary of the model is up to date and has not to be built again
        self._is_binary_restored = False

        self.change_construct(construct)

        self.on_entry_selected: CallbackList[[entries.EntryConstruct]] = CallbackList()
        self.on_root_obj_changed: CallbackList[[t.Any]] = CallbackList()

    @abc.abstractmethod
    def reload(self):
        """
        Reload the ConstructEditor, while remaining expaned elements and selection.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def show_parse_error_message(self, msg: str | None, ex: Exception | None):
        """
        Show an parse error message to the user.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def show_build_error_message(self, msg: str | None, ex: Exception | None):
        """
        Show an build error message to the user.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def show_status(self, path_info: str, bytes_info: str):
        """
        Show an status to the user.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def get_selected_entry(self) -> entries.EntryConstruct | None:
        """
        Get the currently selected entry (or None if nothing is selected).

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def select_entry(self, entry: entries.EntryConstruct) -> None:
        """
        Select an entry programmatically.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def _put_to_clipboard(self, txt: str):
        """
        Put text to the clipboard.

        This has to be implemented by the derived class.
        """

    @abc.abstractmethod
    def _get_from_clipboard(self) -> str | None:
        """
        Get text from the clipboard.

        This has to be implemented by the derived class.
        """

    def copy_entry_value_to_clipboard(self, entry: entries.EntryConstruct):
        """
        Copy the value of the entry to the clipboard.
        """
        copy_txt = entry.obj_str
        self._put_to_clipboard(copy_txt)

    def copy_entry_path_to_clipboard(self, entry: entries.EntryConstruct):
        """
        Copy the path of the entry to the clipboard.
        """
        copy_txt = entries.create_path_str(entry.path)
        self._put_to_clipboard(copy_txt)

    def paste_entry_value_from_clipboard(self, entry: entries.EntryConstruct):
        """
        Paste the value of the entry from the clipboard.
        """
        txt = self._get_from_clipboard()
        if txt is None:
            return

        # TODO: This does not work correctly, because the clipboard only saves
        # strings. So here is a string to entry.obj conversation needed, which is
        # not so easy.
        # self.model.set_value(txt, entry, ConstructEditorColumn.Value)
        # self.on_root_obj_changed.fire(self.root_obj)

    def change_construct(self, constr: cs.Construct[t.Any, t.Any]) -> None:
        """
        Change the construct format, that is used for building/parsing.
        """
        # reset error messages
        self.show_build_error_message(None, None)
        self.show_parse_error_message(None, None)

        # add root name, is none is available
        if constr.name is None:
            constr = "root" / constr

        # modify the copied construct, so that each item also includes metadata for the GUI
        self._construct = include_metadata(constr)

        # create entry from the construct
        self._model.root_entry = entries.create_entry_from_construct(self._model, None, self._construct, None, "")

        self._model.list_viewed_entries.clear()

        # the commands belong to the entries of the previous construct
        self._model.command_processor.clear_commands()

    def change_hide_protected(self, hide_protected: bool) -> None:
        """
        Show/hide protected entries.
        A protected member starts with an undescore (_)
        """
        self._model.hide_protected = hide_protected
        self.reload()

    def parse(self, binary: bytes, **contextkw: t.Any):
        """
        Parse binary data to struct.
        """
        parsed = self._try_parse(binary, contextkw)

        # clear all commands, when new data is set from external
        self._model.command_processor.clear_commands()
        self._show_parsed_binary(parsed)

    def build(self, **contextkw: t.Any) -> bytes:
        """
        Build binary data from struct.
        """
        model = self._model
        if (
            self._is_binary_restored
            and model.binary is not None
            and len(model.pending_changes) == 0
            and self._is_same_context(contextkw)
        ):
            # Building again would drop data, that is not part of the struct (eg. the content of a `cs.Padding`)
            self.show_build_error_message(None, None)
            return model.binary

        try:
            parsed = self._build_and_check(contextkw)
            self.show_build_error_message(None, None)
        except Exception as e:
            self.show_build_error_message(f"Error while building binary data: {type(e).__name__}\n{str(e)}", e)
            raise e

        # The commands are kept, so that the change can still be undone. But the
        # previous binaries cannot be parsed with another context.
        if not self._is_same_context(contextkw):
            model.command_processor.clear_commands()
        self._show_parsed_binary(parsed)

        return parsed.binary

    def _build_and_check(self, contextkw: t.Dict[str, t.Any]) -> _ParsedBinary:
        """
        Build the root object and parse the binary again, so that constructs that
        parses from nothing are shown correctly (eg. cs.Peek, cs.Pointer).

        If the object does not fit to the active branch of an `IfThenElse` or
        `Switch` anymore, the object is adapted to this branch.
        """
        build_log = BranchLog()
        parsed: _ParsedBinary | None = None
        build_error: Exception | None = None
        try:
            with use_branch_log(build_log):
                binary = self._construct.build(self._model.root_obj, **contextkw)
        except Exception as e:
            # A `cs.Rebuild` in front of the conditional may fail, because it
            # already expects the object of the new branch.
            may_have_switched = build_log.switch_seen or build_log.failed_rebuild_seen
            if not may_have_switched or not self._has_same_branches_as_before(contextkw):
                raise
            build_error = e
        else:
            parsed = self._try_parse(binary, contextkw)
            if not build_log.switch_seen and build_log.has_same_branches(parsed.branch_log):
                return parsed
            if not self._has_same_branches_as_before(contextkw):
                return parsed
            if parsed.error is None and self._is_unchanged(parsed.root_obj, build_log, keep_data=True):
                return parsed

        try:
            return self._build_switched(contextkw)
        except Exception:
            # Conditions may differ between parsing and building. So the result is
            # only refused, if it is known to be wrong.
            if parsed is not None and parsed.error is None and not build_log.switch_seen:
                return parsed
            if build_error is not None and not build_log.switch_seen:
                raise build_error
            raise

    def _build_switched(self, contextkw: t.Dict[str, t.Any]) -> _ParsedBinary:
        """
        Build the root object and adapt it to the active branches.

        This discards the data of the previous branch. So it is only accepted if
        all other data is still the same.
        """
        build_log = BranchLog(switching=True)
        with use_branch_log(build_log):
            binary = self._construct.build(self._model.root_obj, **contextkw)

        is_stable = True
        try:
            parsed = self._parse_or_raise(binary, contextkw)

            # Build again, because values that were built before the switched
            # branch may depend on it (eg. a length calculated by `cs.Rebuild`).
            first_binary = binary
            try:
                binary = self._construct.build(parsed.root_obj, **contextkw)
            except Exception:
                # Structs with missing fields due to a `cs.StopIf` cannot be built again
                if not build_log.stop_seen:
                    raise
            if binary != first_binary:
                parsed = self._parse_or_raise(binary, contextkw)
                next_binary = self._construct.build(parsed.root_obj, **contextkw)
                if next_binary != binary:
                    # Calculated values may be different each time (eg. a nonce), but not the data
                    next_parsed = self._parse_or_raise(next_binary, contextkw)
                    is_stable = is_unchanged(parsed.root_obj, next_parsed.root_obj, CompareOptions())
        except Exception as e:
            raise BranchSwitchError(f"the binary data is not valid after switching the branch: {e}") from e

        if not is_stable or not self._is_unchanged(parsed.root_obj, build_log, keep_data=False):
            raise BranchSwitchError(
                "the changed value selects another branch, but this would also change other data or is not stored in the binary data"
            )
        return parsed

    def _is_unchanged(self, new_root_obj: t.Any, build_log: BranchLog, keep_data: bool) -> bool:
        return not self._model.has_lost_changes(new_root_obj) and is_unchanged(
            self._model.root_obj,
            new_root_obj,
            CompareOptions(
                switched_ids=build_log.get_switched_ids(),
                keep_data=keep_data,
                allow_stop=build_log.stop_seen,
                edited=self._model.edited_metadata,
            ),
        )

    def _has_same_branches_as_before(self, contextkw: t.Dict[str, t.Any]) -> bool:
        """
        Check if the original binary still has the same branches. If not, the
        context has changed and not the user has switched the branch.
        """
        binary = self._model.binary
        if binary is None:
            return True
        return self._try_parse(binary, contextkw).branch_log.has_same_branches(self._parse_log)

    def _is_same_context(self, contextkw: t.Dict[str, t.Any]) -> bool:
        """
        Check if the context is the same as for the last parsing.
        """
        old = self._contextkw
        try:
            return old.keys() == contextkw.keys() and all(old[k] is v or bool(old[k] == v) for k, v in contextkw.items())
        except Exception:
            return False

    def _try_parse(self, binary: bytes, contextkw: t.Dict[str, t.Any]) -> _ParsedBinary:
        log = BranchLog()
        root_obj: t.Any = None
        error: Exception | None = None
        with use_branch_log(log):
            try:
                root_obj = self._construct.parse(binary, **contextkw)
            except Exception as e:
                error = e
        return _ParsedBinary(binary, root_obj, error, contextkw, log)

    def _parse_or_raise(self, binary: bytes, contextkw: t.Dict[str, t.Any]) -> _ParsedBinary:
        parsed = self._try_parse(binary, contextkw)
        if parsed.error is not None:
            raise parsed.error
        return parsed

    def _show_parsed_binary(self, parsed: _ParsedBinary) -> None:
        self._contextkw = parsed.contextkw
        self._parse_log = parsed.branch_log
        self._model.set_root_obj(parsed.root_obj, bytes(parsed.binary))
        self._show_parse_error(parsed.error)
        self.reload()

    def _show_parse_error(self, error: Exception | None) -> None:
        if error is None:
            self.show_parse_error_message(None, None)
        else:
            self.show_parse_error_message(f"Error while parsing binary data: {type(error).__name__}\n{str(error)}", error)

    def _parse_restored_binary(self, binary: bytes) -> t.Any:
        parsed = self._try_parse(binary, self._contextkw)
        self._parse_log = parsed.branch_log
        self._show_parse_error(parsed.error)
        return parsed.root_obj

    def undo(self) -> None:
        """
        Undo the last change of a value.
        """
        self._run_exclusive(self._undo)

    def redo(self) -> None:
        """
        Redo the last undone change of a value.
        """
        self._run_exclusive(self._redo)

    def _undo(self) -> None:
        if not self._model.command_processor.undo():
            return
        self.reload()
        self._is_binary_restored = True
        try:
            self.on_root_obj_changed.fire(self._model.root_obj)
        finally:
            self._is_binary_restored = False

    def _redo(self) -> None:
        if not self._model.command_processor.redo():
            return
        self.reload()
        self.on_root_obj_changed.fire(self._model.root_obj)

    def set_entry_to_default(self, entry: entries.EntryConstruct) -> None:
        """
        Set the value of an entry to its default value.
        """
        self._model.set_to_default(entry)
        self._notify_root_obj_changed()

    def _notify_root_obj_changed(self) -> None:
        """
        Inform about a change that was made by the user.
        """
        self._run_exclusive(lambda: self.on_root_obj_changed.fire(self._model.root_obj))

    def _run_exclusive(self, action: t.Callable[[], None]) -> None:
        """
        Run the action, or defer it until the currently running one is finished.
        """
        self._deferred_actions.append(action)
        if self._is_busy:
            return
        self._is_busy = True
        error: Exception | None = None
        try:
            while len(self._deferred_actions) > 0:
                try:
                    self._deferred_actions.pop(0)()
                except Exception as e:
                    error = error or e  # the other actions have to be executed anyway
        finally:
            self._is_busy = False
        if error is not None:
            raise error

    @abc.abstractmethod
    def expand_entry(self, entry: entries.EntryConstruct):
        """
        Expand an entry.

        This has to be implemented by the derived class.
        """

    def expand_children(self, entry: entries.EntryConstruct):
        """
        Expand all children of an entry recursively including the entry itself.
        """
        self.expand_entry(entry)

        subentries = entry.subentries
        if subentries is not None:
            for sub_entry in subentries:
                self.expand_children(sub_entry)

    def expand_all(self):
        """
        Expand all entries.
        """
        if self._model.root_entry is not None:
            self.expand_children(self._model.root_entry)

    def expand_level(self, level: int):
        """
        Expand all Entries to Level ... (0=root level)
        """

        def dvc_expand(entry: entries.EntryConstruct, current_level: int):
            subentries = entry.subentries
            if subentries is None:
                return

            self.expand_entry(entry)

            if current_level < level:
                for sub_entry in subentries:
                    dvc_expand(sub_entry, current_level + 1)

        if self._model.root_entry:
            dvc_expand(self._model.root_entry, 1)

    @abc.abstractmethod
    def collapse_entry(self, entry: entries.EntryConstruct):
        """
        Collapse an entry.

        This has to be implemented by the derived class.
        """

    def collapse_children(self, entry: entries.EntryConstruct):
        """
        Collapse all children of an entry recursively including the entry itself.
        """
        subentries = entry.subentries
        if subentries is not None:
            for sub_entry in subentries:
                self.collapse_children(sub_entry)

        self.collapse_entry(entry)

    def collapse_all(self):
        """
        Collapse all entries.
        """
        if self._model.root_entry:
            self.collapse_children(self._model.root_entry)

    def restore_expansion_from_model(self, entry: entries.EntryConstruct):
        """
        Restore the expansion state from the model recursively.

        While reloading the view in some frameworks (eg. wxPython) the expansion
        state of the entries get lost. Because auf this, the expansion state is
        saved in the model data itself an with this method the expansion state
        of the model can be restored.
        """
        visible_entry = entry.get_visible_row_entry()
        if visible_entry is None:
            return

        row_expanded = visible_entry.row_expanded
        subentries = self._model.get_children(entry)
        for subentry in subentries:
            self.restore_expansion_from_model(subentry)

        if row_expanded is True:
            self.expand_entry(visible_entry)
        else:
            self.collapse_entry(visible_entry)

    def enable_list_view(self, entry: entries.EntryConstruct):
        """
        Enable the list view for an entry.
        """
        if self.is_list_view_enabled(entry):
            return

        self._model.list_viewed_entries.append(entry)
        self.reload()

        # collapse all subentries without the entry itself,
        # so that the list can be seen better.
        self.collapse_children(entry)
        self.expand_entry(entry)

    def disable_list_view(self, entry: entries.EntryConstruct):
        """
        Disable the list view for an entry.
        """
        if not self.is_list_view_enabled(entry):
            return

        self._model.list_viewed_entries.remove(entry)
        self.reload()

    def is_list_view_enabled(self, entry: entries.EntryConstruct) -> bool:
        """
        Check if an entry is shown in a list view.
        """
        if entry in self._model.list_viewed_entries:
            return True
        return False

    @property
    def construct(self) -> cs.Construct[t.Any, t.Any]:
        """
        Construct that is used for displaying.
        """
        return self._construct

    @construct.setter
    def construct(self, constr: cs.Construct[t.Any, t.Any]):
        self.change_construct(constr)

    @property
    def hide_protected(self) -> bool:
        """
        Hide protected members.
        A protected member starts with an undescore (_)
        """
        return self._model.hide_protected

    @hide_protected.setter
    def hide_protected(self, hide_protected: bool):
        self.change_hide_protected(hide_protected)

    @property
    def root_obj(self) -> t.Any:
        """
        Root object that is displayed
        """
        return self._model.root_obj

    @property
    def model(self) -> ConstructEditorModel:
        """
        Model with the displayed data.
        """
        return self._model

    # Internals ###############################################################
    def _get_list_viewed_column_count(self):
        """
        Get the count of all list viewed columns.
        """
        column_count = 0
        for list_viewed_entry in self._model.list_viewed_entries:
            # eg. the entry belongs to the inactive branch of an `IfThenElse`
            if not self._model.is_active(list_viewed_entry):
                continue
            if list_viewed_entry.subentries is None:
                continue
            for subentry in list_viewed_entry.subentries:
                flat_list = self._model.create_flat_subentry_list(subentry)
                column_count = max(column_count, len(flat_list))
        return column_count

    def _get_list_viewed_column_names(self, selected_entry: entries.EntryConstruct) -> t.List[str]:
        """
        Get the names of all list viewed columns.

        The selected entry is used to get the column names. If there are more
        columns than subentries in the selected entry or no selected entry is
        passed, the column number is used as label.
        """
        column_names: t.List[str] = []
        flat_list = self._model.create_flat_subentry_list(selected_entry)
        for entry in flat_list:
            column_path = entry.path
            column_path = column_path[len(selected_entry.path) :]  # remove the path from the selected_entry
            column_names.append(entries.create_path_str(column_path))
        return column_names

    def _refresh_status_bar(self, entry: entries.EntryConstruct | None) -> None:
        if entry is None:
            self.show_status("", "")
            return

        path_info = entries.create_path_str(entry.path)
        bytes_info = ""
        stream_infos = entry.get_stream_infos()

        # Show byte range only when no nested streams are used
        if len(stream_infos) == 1:
            byte_range = stream_infos[0].byte_range
            start = byte_range[0]
            end = byte_range[1] - 1
            size = end - start + 1
            if size > 0:
                bytes_info = f"Bytes: {start:n}-{end:n} ({size:n})"
        self.show_status(path_info, bytes_info)
