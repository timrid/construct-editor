"""
Helpers to build objects, whose `IfThenElse`/`Switch` branch has changed since they were parsed.

If the user edits a value, that a condition depends on, the object of the
conditional still belongs to the old branch. This is resolved while building,
because only there the condition can be evaluated with the correct context
(including `Computed` values, nested constructs, parent contexts, ...). The
edited object itself is never modified. So if anything fails, nothing is lost.

Objects are only adapted to another branch, if a `BranchLog` with
`switching=True` is active. Otherwise building works like without the editor.
"""

from __future__ import annotations

import contextlib
import io
import typing as t
from collections import Counter
from contextvars import ContextVar

import construct as cs


class BranchSwitchError(cs.ConstructError):
    """The active branch of an `IfThenElse`/`Switch` cannot be switched."""


class _DefaultType:
    """
    Placeholder for an object that does not exist yet. A construct that has to
    build this placeholder builds its default value instead.
    """

    def __repr__(self) -> str:
        return "DEFAULT"

    def __len__(self) -> int:
        # eg. for `Rebuild(Byte, len_(this.items))`
        return 0


DEFAULT = _DefaultType()


class BranchLog:
    """
    Log of all branches that got active while parsing or building.

    :param switching: Adapt objects that do not belong to the active branch.
    """

    def __init__(self, switching: bool = False) -> None:
        self.switching = switching
        self._active: t.List[t.Any] = []
        self._switched: t.List[t.Any] = []

        # These flags are never reset, even if the switch was only part of a
        # failed try (eg. of an option of a `Select`).
        self.switch_seen = False
        self.stop_seen = False

    def add(self, branch: t.Any, switched: bool = False) -> None:
        self._active.append(branch)
        if switched:
            self._switched.append(branch)
            self.switch_seen = True

    def get_state(self) -> t.Tuple[int, int]:
        return len(self._active), len(self._switched)

    def restore_state(self, state: t.Tuple[int, int]) -> None:
        """Forget everything that was logged after `get_state` (eg. because this try has failed)."""
        del self._active[state[0] :]
        del self._switched[state[1] :]

    def get_switched_ids(self) -> t.Set[int]:
        return {id(branch) for branch in self._switched}

    def has_same_branches(self, other: BranchLog) -> bool:
        return Counter(map(id, self._active)) == Counter(map(id, other._active))


_current_log: ContextVar[BranchLog | None] = ContextVar("construct_editor_branch_log", default=None)


def get_branch_log() -> BranchLog | None:
    return _current_log.get()


@contextlib.contextmanager
def use_branch_log(log: BranchLog | None) -> t.Generator[None, None, None]:
    """Use this log within the `with` statement."""
    token = _current_log.set(log)
    try:
        yield
    finally:
        _current_log.reset(token)


def try_build(
    build: t.Callable[[t.Any], t.Any],
    stream: t.Any,
    path: str,
    check: t.Callable[[io.BytesIO, int], None] | None = None,
) -> t.Any:
    """
    Call `build` with a temporary stream and take over the written data only on success.

    :param check: Called with the temporary stream and the start offset of the
        built data. It has to raise an exception if the data is not acceptable.
    """
    is_seekable = isinstance(stream, io.BytesIO)  # not the case for eg. `RestreamedBytesIO`
    data_before: bytes = stream.getvalue() if is_seekable else b""
    offset: int = stream.tell() if is_seekable else 0

    temp_stream = io.BytesIO(data_before)
    temp_stream.seek(offset)
    buildret = build(temp_stream)
    end = temp_stream.tell()
    data = temp_stream.getvalue()

    if check is not None:
        check(temp_stream, offset)

    if is_seekable:
        stream.seek(0)
        stream.write(data)
        stream.seek(end)
    else:
        cs.stream_write(stream, data, len(data), path)
    return buildret


def build_default_value(construct: t.Any, stream: t.Any, context: t.Any, path: str) -> t.Any:
    """
    Build the default value of a construct without children: the zero value, or
    the first accepted value if zero is not valid.
    """
    if construct.flagbuildnone:
        # the construct knows its value itself (eg. `Const`, `Computed`, ...)
        return construct._build(None, stream, context, path)

    error: Exception | None = None
    for data, is_padding in _get_default_data(construct, context, path):
        try:
            parse_stream = io.BytesIO(data)
            obj = construct._parse(parse_stream, context, path)
            if is_padding and parse_stream.tell() == len(data):
                continue  # greedy constructs shouldn't get the whole padding
            temp_stream = io.BytesIO()
            construct._build(obj, temp_stream, context, path)
        except Exception as e:
            error = error or e
            continue
        built = temp_stream.getvalue()
        cs.stream_write(stream, built, len(built), path)
        return obj
    raise BranchSwitchError(f"no default value available for {construct!r}", path=path) from error


def _get_default_data(construct: t.Any, context: t.Any, path: str) -> t.Iterator[t.Tuple[bytes, bool]]:
    try:
        size: int = construct._sizeof(context, path)
    except Exception:
        # variable size: Try to consume nothing (eg. `GreedyBytes`) and
        # otherwise as many zeros as needed (eg. `VarInt`, `CString`).
        yield b"", False
        yield bytes(64), True
        return

    yield bytes(size), False
    if isinstance(construct, cs.Validator) and size > 0:
        # eg. `OneOf`, for which zero is not valid
        for value in range(1, 256):
            yield value.to_bytes(size, "big"), False
            yield value.to_bytes(size, "little"), False
