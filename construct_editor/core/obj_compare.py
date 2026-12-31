"""
Helpers to compare parsed objects.

After switching the branch of an `IfThenElse`/`Switch` these are used to make
sure, that no other data was changed by accident.
"""

from __future__ import annotations

import dataclasses
import io
import typing as t

import construct as cs
import construct_typed as cst

from construct_editor.core.preprocessor import GuiMetaData, NoneWithGuiMetadata, get_gui_metadata, iter_gui_metadata

# Values of these constructs are not data on their own, but derived from something else
_DERIVED = (
    cs.Computed,
    cs.Rebuild,
    cs.Checksum,
    cs.Peek,
    cs.Check,
    cs.StopIf,
    cs.Seek,
    type(cs.Tell),
    type(cs.Index),
    type(cs.Terminated),
)

_ENUMS = (cs.Enum, cs.FlagsEnum, cst.TEnum, cst.TFlagsEnum)

# Entries that are added to the parsed objects, but are not part of the data
_INTERNAL_NAMES = ("_io", "_flagsenum", "__construct_editor_metadata__")


@dataclasses.dataclass
class CompareOptions:
    """
    :param switched_ids: Ids of all branches to which it is allowed to switch.
    :param keep_data: The data in switched branches has to be the same too.
    :param allow_stop: Allow missing data at the end of a struct (because of a `StopIf`).
    :param edited: Metadata of all edited values. Other values that show the same bytes may change too.
    """

    switched_ids: t.Set[int] = dataclasses.field(default_factory=lambda: set[int]())
    keep_data: bool = False
    allow_stop: bool = False
    edited: t.List[GuiMetaData] = dataclasses.field(default_factory=lambda: list[GuiMetaData]())


def is_unchanged(old: t.Any, new: t.Any, options: CompareOptions) -> bool:
    """
    Check if the new object has the same data as the old one, except of the
    data in switched branches.
    """
    old_metadata = list(iter_gui_metadata(old))
    new_metadata = list(iter_gui_metadata(new))

    old_by_construct = {id(m["construct"]): m for m in old_metadata}
    for new_m in new_metadata:
        old_m = old_by_construct.get(id(new_m["construct"]))
        if old_m is None or old_m.get("branch") is new_m.get("branch"):
            continue
        if id(new_m.get("branch")) not in options.switched_ids:
            return False
        return (not options.keep_data) or is_data_kept(old, new)

    if _is_derived(old_metadata) or _is_derived(new_metadata):
        return True
    if old is None and any(isinstance(m["construct"], cs.Default) for m in new_metadata):
        return True  # the value was removed by the user to get the default value
    if _shows_edited_bytes(old_metadata, options.edited):
        return True
    if _is_none(old) or _is_none(new):
        return _is_none(old) and _is_none(new)

    old_fields = _get_fields(old)
    new_fields = _get_fields(new)
    if old_fields is not None and new_fields is not None:
        old_names = list(old_fields)
        new_names = list(new_fields)
        if options.allow_stop:
            old_names = old_names[: len(new_names)]
        if set(old_names) == set(new_names):
            return all(is_unchanged(old_fields[n], new_fields[n], options) for n in new_names)
    elif isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(is_unchanged(o, n, options) for o, n in zip(old, new))
    elif _is_equal(old, new):
        return True

    # The edited value may have another representation (eg. an rounded float)
    return len(new_metadata) > 0 and _has_equal_binary(old, new, new_metadata[-1])


def is_data_kept(old: t.Any, new: t.Any) -> bool:
    """Check if the whole data of the new object is taken from the old one."""
    new_metadata = list(iter_gui_metadata(new))
    if _is_derived(new_metadata):
        return True
    if _is_none(old) or _is_none(new):
        return _is_none(old) and _is_none(new)

    # The new branch may show a number as a label or as flags
    if isinstance(old, int) and any(isinstance(m["construct"], _ENUMS) for m in new_metadata):
        return _has_equal_binary(old, new, new_metadata[-1])

    old_fields = _get_fields(old)
    new_fields = _get_fields(new)
    if old_fields is not None and new_fields is not None:
        return all(
            is_data_kept(old_fields[name], value) if name in old_fields else _needs_no_data(value)
            for name, value in new_fields.items()
        )
    if isinstance(old, list) and isinstance(new, list):
        return len(old) == len(new) and all(is_data_kept(o, n) for o, n in zip(old, new))
    if _is_equal(old, new):
        return True

    # The new branch may have a lower precision
    is_float = isinstance(old, float) and isinstance(new, float)
    return is_float and len(new_metadata) > 0 and _has_equal_binary(old, new, new_metadata[-1])


def _is_derived(metadata: t.List[GuiMetaData]) -> bool:
    return any(isinstance(m["construct"], _DERIVED) for m in metadata)


def _needs_no_data(obj: t.Any) -> bool:
    """Check if the object can be built without any data (eg. `cs.Default`)"""
    metadata = get_gui_metadata(obj)
    return _is_none(obj) or (metadata is not None and bool(metadata["construct"].flagbuildnone))


def _shows_edited_bytes(metadata: t.List[GuiMetaData], edited: t.List[GuiMetaData]) -> bool:
    """Check if a `cs.Pointer` refers to bytes that were edited at another place"""
    if not any(isinstance(m["construct"], cs.Pointer) for m in metadata):
        return False
    start, end = metadata[-1]["byte_range"]
    return any(
        e["stream"] is metadata[-1]["stream"] and start < e["byte_range"][1] and e["byte_range"][0] < end for e in edited
    )


def _is_none(obj: t.Any) -> bool:
    return obj is None or isinstance(obj, NoneWithGuiMetadata)


def _is_equal(old: t.Any, new: t.Any) -> bool:
    try:
        return bool(old == new)
    except Exception:
        return False


def _get_fields(obj: t.Any) -> t.Dict[t.Any, t.Any] | None:
    if isinstance(obj, dict):
        return {name: value for name, value in obj.items() if name not in _INTERNAL_NAMES}
    if isinstance(obj, cst.DataclassMixin):
        return {field.name: getattr(obj, field.name) for field in dataclasses.fields(obj)}  # type: ignore
    return None


def _has_equal_binary(old: t.Any, new: t.Any, metadata: GuiMetaData) -> bool:
    construct: t.Any = metadata["construct"]
    if isinstance(construct, (cs.Struct, cst.DataclassStruct, cs.Array, cs.GreedyRange, cs.IfThenElse, cs.Switch, cs.Select)):
        return False
    binaries: t.List[bytes] = []
    for obj in (old, new):
        stream = io.BytesIO()
        try:
            construct._build(obj, stream, metadata["context"], "")
        except Exception:
            return False
        binaries.append(stream.getvalue())
    return binaries[0] == binaries[1]
