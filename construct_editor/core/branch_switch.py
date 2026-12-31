"""
Helpers to build objects, whose `IfThenElse`/`Switch` branch has changed since they were parsed.

If the user edits a value, that a condition depends on, the object of the
conditional still belongs to the old branch. This is resolved while building,
because only there the condition can be evaluated with the correct context
(including `Computed` values, nested constructs, parent contexts, ...). The
edited object itself is never modified. So if anything fails, nothing is lost.
"""

from __future__ import annotations

import contextlib
import io
import typing as t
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


DEFAULT = _DefaultType()


class BranchLog:
    """Log of all branches that got active while parsing or building."""

    def __init__(self) -> None:
        self._active: t.List[t.Any] = []
        self._switched: t.List[t.Any] = []

    def add(self, branch: t.Any, switched: bool = False) -> None:
        self._active.append(branch)
        if switched:
            self._switched.append(branch)

    def get_state(self) -> t.Tuple[int, int]:
        return len(self._active), len(self._switched)

    def restore_state(self, state: t.Tuple[int, int]) -> None:
        """Forget everything that was logged after `get_state` (eg. because this try has failed)."""
        del self._active[state[0] :]
        del self._switched[state[1] :]

    @property
    def has_switched(self) -> bool:
        return len(self._switched) > 0

    def _count(self, branch: t.Any) -> int:
        return sum(1 for b in self._active if b is branch)

    def is_confirmed_by(self, parse_log: BranchLog) -> bool:
        """
        Check if all switched branches are also active when the built binary is
        parsed again. While parsing, more branches than necessary may be logged
        (eg. from failed options of a `Select`), but never less.
        """
        return all(parse_log._count(b) >= self._count(b) for b in self._switched)


_current_log: ContextVar[BranchLog | None] = ContextVar("construct_editor_branch_log", default=None)


def get_branch_log() -> BranchLog | None:
    return _current_log.get()


@contextlib.contextmanager
def record_branches() -> t.Generator[BranchLog, None, None]:
    """Log all active branches within the `with` statement."""
    log = BranchLog()
    token = _current_log.set(log)
    try:
        yield log
    finally:
        _current_log.reset(token)


def try_build(
    build: t.Callable[[t.Any], t.Any],
    stream: t.Any,
    path: str,
    forbid_writes_before: bool = False,
) -> t.Any:
    """
    Call `build` with a temporary stream and take over the written data only on success.

    :param forbid_writes_before: Fail, if data in front of the current stream
        position gets changed (eg. by a `Pointer` with a default offset).
    """
    if not isinstance(stream, io.BytesIO):
        # eg. `RestreamedBytesIO`, which is not seekable
        temp_stream = io.BytesIO()
        buildret = build(temp_stream)
        data = temp_stream.getvalue()
        cs.stream_write(stream, data, len(data), path)
        return buildret

    data_before = stream.getvalue()
    offset = stream.tell()
    temp_stream = io.BytesIO(data_before)
    temp_stream.seek(offset)

    buildret = build(temp_stream)

    data = temp_stream.getvalue()
    if forbid_writes_before and data[:offset] != data_before[:offset]:
        raise BranchSwitchError("default object of the new branch would overwrite other data", path=path)
    stream.seek(0)
    stream.write(data)
    stream.seek(temp_stream.tell())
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
    for data in _get_default_data(construct, context, path):
        try:
            obj = construct._parse(io.BytesIO(data), context, path)
            return try_build(lambda s, obj=obj: construct._build(obj, s, context, path), stream, path)
        except Exception as e:
            error = error or e
    raise BranchSwitchError(f"no default value available for {construct!r}", path=path) from error


def _get_default_data(construct: t.Any, context: t.Any, path: str) -> t.Iterator[bytes]:
    try:
        size: int = construct._sizeof(context, path)
    except Exception:
        # variable size: Try to consume nothing (eg. `GreedyBytes`) and
        # otherwise as many zeros as needed (eg. `VarInt`, `CString`).
        yield b""
        yield bytes(64)
        return

    yield bytes(size)
    if isinstance(construct, cs.Validator) and size > 0:
        # eg. `OneOf`, for which zero is not valid
        for value in range(1, 256):
            yield value.to_bytes(size, "big")
            yield value.to_bytes(size, "little")
