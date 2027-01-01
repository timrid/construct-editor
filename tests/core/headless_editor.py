"""Editor without a GUI for testing the framework-agnostic logic."""

from __future__ import annotations

import typing as t

from construct_editor.core.construct_editor import ConstructEditor
from construct_editor.core.entries import EntryConstruct
from construct_editor.core.model import ConstructEditorColumn, ConstructEditorModel


class HeadlessModel(ConstructEditorModel):
    def on_value_changed(self, entry: EntryConstruct) -> None:
        pass


class HeadlessEditor(ConstructEditor):
    """Editor without a GUI, that rebuilds the binary after each change like the `WxConstructHexEditor`."""

    def __init__(self, construct: t.Any, binary: bytes, **contextkw: t.Any) -> None:
        self.build_error: Exception | None = None
        self.parse_error: Exception | None = None
        self.contextkw = contextkw
        self.binary = binary
        super().__init__(construct, HeadlessModel())
        self.on_root_obj_changed.append(lambda _: self._rebuild())
        self.parse(binary, **contextkw)
        assert self.parse_error is None

    def _rebuild(self) -> None:
        try:
            self.binary = self.build(**self.contextkw)
        except Exception:
            pass  # the error is available in `build_error`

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


def from_hex(txt: str) -> bytes:
    return bytes.fromhex(txt)
