from __future__ import annotations

import copy
import enum
import io
import typing as t

import construct as cs
import construct_typed as cst
import wrapt
from typing_extensions import NotRequired

from construct_editor.core.branch_switch import (
    DEFAULT,
    MAX_DEFAULT_ITEMS,
    BranchSwitchError,
    TempStream,
    build_default_value,
    get_branch_log,
    try_build,
    use_branch_log,
)


class GuiMetaData(t.TypedDict):
    byte_range: t.Tuple[int, int]
    construct: cst.Construct[t.Any, t.Any]
    context: cst.Context
    stream: io.BytesIO
    child_gui_metadata: GuiMetaData | None
    # active branch, only available for `cs.IfThenElse` and `cs.Switch`
    branch: NotRequired[cs.Construct[t.Any, t.Any]]


class IntWithGuiMetadata(int):
    pass


class FloatWithGuiMetadata(float):
    pass


class BytesWithGuiMetadata(bytes):
    pass


class BytearrayWithGuiMetadata(bytearray):
    pass


class StrWithGuiMetadata(str):
    pass


class NoneWithGuiMetadata:
    pass


class ObjProxyWithGuiMetaData(wrapt.ObjectProxy[t.Any]):
    __slots__ = "__construct_editor_metadata__"

    def __init__(self, wrapped: t.Any, gui_metadata: GuiMetaData):
        super(ObjProxyWithGuiMetaData, self).__init__(wrapped)
        wrapt.ObjectProxy.__setattr__(
            self, "__construct_editor_metadata__", gui_metadata
        )


def get_gui_metadata(obj: t.Any) -> GuiMetaData | None:
    """Get the GUI metadata if they are available"""
    try:
        return getattr(obj, "__construct_editor_metadata__")
    except Exception:
        return None


def iter_gui_metadata(obj: t.Any) -> t.Iterator[GuiMetaData]:
    """Iterate over the GUI metadata from the outermost to the innermost construct"""
    metadata = get_gui_metadata(obj)
    while metadata is not None:
        yield metadata
        metadata = metadata["child_gui_metadata"]


def find_gui_metadata(obj: t.Any, construct: t.Any) -> GuiMetaData | None:
    """Get the GUI metadata of a specific construct"""
    return next((m for m in iter_gui_metadata(obj) if m["construct"] is construct), None)


def add_gui_metadata(obj: t.Any, gui_metadata: GuiMetaData) -> t.Any:
    """
    Append the private field "__construct_editor_metadata__" to an object
    """
    obj_type = type(obj)
    if isinstance(obj, enum.Enum):
        obj = ObjProxyWithGuiMetaData(obj, gui_metadata)
    elif (obj_type is int) or (obj_type is bool):
        obj = IntWithGuiMetadata(obj)
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj_type is float:
        obj = FloatWithGuiMetadata(obj)
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj_type is bytes:
        obj = BytesWithGuiMetadata(obj)
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj_type is bytearray:
        obj = BytearrayWithGuiMetadata(obj)
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj_type is str:
        obj = StrWithGuiMetadata(obj)
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj_type is cs.EnumIntegerString:
        # `cs.Enum` returns the same object for every occurrence of a label, so a copy is needed
        obj = cs.EnumIntegerString.new(obj.intvalue, str(obj))
        obj.__construct_editor_metadata__ = gui_metadata
    elif obj is None:
        obj = NoneWithGuiMetadata()
        obj.__construct_editor_metadata__ = gui_metadata
    else:
        try:
            obj.__construct_editor_metadata__ = gui_metadata  # type: ignore
        except AttributeError:
            raise ValueError(f"add_gui_metadata dont work with type of {type(obj)}")
    return obj


class IncludeGuiMetaData(cst.Subconstruct[t.Any, t.Any, t.Any, t.Any]):
    """Include GUI metadata to the parsed object"""

    def __init__(self, subcon, bitwise: bool):
        super().__init__(subcon)  # type: ignore
        self.bitwise = bitwise

    def _parse(self, stream, context, path):
        offset_start = cs.stream_tell(stream, path)
        obj, branch = self._parse_obj(stream, context, path)
        offset_end = cs.stream_tell(stream, path)

        # Maybe the obj has already gui_metadata. Read it
        # out and save it in the parent gui_metadata object.
        child_gui_metadata = get_gui_metadata(obj)

        if self.bitwise is True:
            stream._construct_bitstream_flag = True

        gui_metadata = GuiMetaData(
            byte_range=(offset_start, offset_end),
            construct=self.subcon,
            context=context,
            stream=stream,
            child_gui_metadata=child_gui_metadata,
        )
        if branch is not None:
            gui_metadata["branch"] = branch

        return add_gui_metadata(obj, gui_metadata)

    def _parse_obj(self, stream, context, path) -> t.Tuple[t.Any, t.Any | None]:
        """Parse the object. Returns the object and the active branch, if there is one."""
        return self.subcon._parsereport(stream, context, path), None  # type: ignore

    def _build(self, obj, stream, context, path) -> t.Any:
        log = get_branch_log()
        if log is None:
            return self._build_obj(obj, stream, context, path)

        log_state = log.get_state()
        try:
            if obj is DEFAULT:
                return self._build_default(stream, context, path)
            elif log.switching:
                return self._build_switching(obj, stream, context, path)
            else:
                return self._build_obj(obj, stream, context, path)
        except Exception as e:
            if isinstance(e, cs.StopFieldError):
                log.stop_seen = True
            if isinstance(self.subcon, cs.Rebuild):
                log.failed_rebuild_seen = True
            # The error may be caught by a parent (eg. `cs.Select`)
            log.restore_state(log_state)
            raise

    def _build_obj(self, obj, stream, context, path) -> t.Any:
        buildret = self.subcon._build(obj, stream, context, path)
        # Without an object the built value is needed in the context (eg. the
        # count of a `cs.PrefixedArray`)
        return buildret if obj is None else obj

    def _build_switching(self, obj, stream, context, path) -> t.Any:
        """
        Build with the possibility to switch branches.

        The return value is used in the context of the following constructs. So
        it has to be the really built value (eg. the new value of a
        `cs.Computed`), and not the maybe outdated one of `obj`.
        """
        constr: t.Any = self.subcon
        if _is_plain_dataclass_struct(constr):
            fields = constr._encode(obj, context, path)
            buildret = constr.subcon._build(fields, stream, context, path)
            return _update_dataclass(obj, fields, buildret)

        if isinstance(constr, cs.Rebuild):
            return self._build_rebuild(obj, stream, context, path)
        if isinstance(constr, _RETURN_INPUT):
            return self._build_and_parse(obj, stream, context, path)

        buildret = constr._build(obj, stream, context, path)
        if isinstance(constr, type(cs.Pass)):
            return None
        if buildret is None and not isinstance(constr, cs.Computed):
            return obj
        return buildret

    def _build_default(self, stream, context, path) -> t.Any:
        """Build the default value of this construct, because there is no object available"""
        constr: t.Any = self.subcon

        if isinstance(constr, cst.DataclassStruct):
            if _is_plain_dataclass_struct(constr):
                return constr._decode(constr.subcon._build(DEFAULT, stream, context, path), context, path)  # type: ignore
            # the subclass may write additional data
            obj = constr._decode(constr.subcon._build(DEFAULT, io.BytesIO(), context, path), context, path)  # type: ignore
            constr._build(obj, stream, context, path)
            return obj
        elif isinstance(constr, cs.Struct):
            fields = cs.Container((sc.name, DEFAULT) for sc in constr.subcons if sc.name)
            return constr._build(fields, stream, context, path)
        elif isinstance(constr, cs.Array):
            count = cs.evaluate(constr.count, context)
            if count > MAX_DEFAULT_ITEMS:
                raise BranchSwitchError(f"too many default items ({count})", path=path)
            return constr._build([DEFAULT] * count, stream, context, path)
        elif isinstance(constr, cs.GreedyRange):
            return constr._build([], stream, context, path)
        elif isinstance(constr, cs.Peek):
            return None
        elif isinstance(constr, cs.Rebuild):
            return self._build_rebuild(DEFAULT, stream, context, path)
        elif isinstance(constr, _RETURN_INPUT):
            return self._build_and_parse(DEFAULT, stream, context, path)
        elif isinstance(constr, (cs.Const, cs.Default)):
            return constr._build(None, stream, context, path)
        elif isinstance(constr, (*_DEFAULT_PASSTHROUGH, *custom_subconstructs)):
            return constr._build(DEFAULT, stream, context, path)
        else:
            return build_default_value(constr, stream, context, path)

    def _build_rebuild(self, obj, stream, context, path) -> t.Any:
        constr: t.Any = self.subcon
        try:
            return try_build(lambda s: constr._build(None, s, context, path), stream, path)
        except Exception:
            # The value may depend on objects that do not fit to the active
            # branch yet. The correct value is calculated by the next build.
            if obj is None or isinstance(obj, NoneWithGuiMetadata):
                obj = DEFAULT
            return constr.subcon._build(obj, stream, context, path)

    def _build_and_parse(self, obj, stream, context, path) -> t.Any:
        """Build constructs that only return their input and get the really built value by parsing"""
        constr: t.Any = self.subcon
        temp_stream = io.BytesIO()
        constr._build(obj, temp_stream, context, path)
        data = temp_stream.getvalue()
        cs.stream_write(stream, data, len(data), path)
        try:
            with use_branch_log(None):
                return constr._parsereport(io.BytesIO(data), context, path)
        except Exception:
            return None if obj is DEFAULT else obj

    # passthrought attribute access
    def __getattr__(self, name):
        return getattr(self.subcon, name)


class IncludeGuiMetaDataConditional(IncludeGuiMetaData):
    """
    Include GUI metadata to the parsed object of a `cs.IfThenElse` or `cs.Switch`.

    If another branch than while parsing is active when building, the object is
    kept if the new branch can build it. Otherwise the default value of the new
    branch is built.
    """

    def _get_branch(self, context) -> t.Any:
        constr: t.Any = self.subcon
        if isinstance(constr, cs.IfThenElse):
            return constr.thensubcon if cs.evaluate(constr.condfunc, context) else constr.elsesubcon
        return constr.cases.get(cs.evaluate(constr.keyfunc, context), constr.default)

    def _is_customized(self, method: str) -> bool:
        """Check if a subclass of `cs.IfThenElse` or `cs.Switch` has overridden the method"""
        base: t.Any = cs.IfThenElse if isinstance(self.subcon, cs.IfThenElse) else cs.Switch
        return getattr(type(self.subcon), method) is not getattr(base, method)

    def _parse_obj(self, stream, context, path) -> t.Tuple[t.Any, t.Any | None]:
        # The condition may have side effects (eg. reading from the stream), so
        # it should be evaluated only once.
        branch = self._get_branch(context)
        log = get_branch_log()
        log_state = log.get_state() if log is not None else None
        if log is not None:
            log.add(branch)

        try:
            if self._is_customized("_parse"):
                obj = self.subcon._parsereport(stream, context, path)
            else:
                obj = branch._parsereport(stream, context, path)
        except Exception:
            # The error may be caught by a parent (eg. `cs.Select`)
            if log is not None and log_state is not None:
                log.restore_state(log_state)
            raise
        return obj, branch

    def _build_branch(self, branch, obj, stream, context, path) -> t.Any:
        if self._is_customized("_build"):
            return self.subcon._build(obj, stream, context, path)
        return branch._build(obj, stream, context, path)

    def _get_logged_branch(self, obj: t.Any, context: t.Any) -> t.Tuple[t.Any, bool]:
        """Get and log the active branch. Also returns True, if the object belongs to another branch."""
        branch = self._get_branch(context)
        metadata = find_gui_metadata(obj, self.subcon)
        parsed_branch = metadata.get("branch") if metadata is not None else None
        switched = (parsed_branch is not None) and (parsed_branch is not branch)
        log = get_branch_log()
        if log is not None:
            log.add(branch, switched)
        return branch, switched

    def _build_obj(self, obj, stream, context, path) -> t.Any:
        branch, _ = self._get_logged_branch(obj, context)
        buildret = self._build_branch(branch, obj, stream, context, path)
        return buildret if obj is None else obj

    def _build_default(self, stream, context, path) -> t.Any:
        branch, _ = self._get_logged_branch(DEFAULT, context)
        return self._build_branch(branch, DEFAULT, stream, context, path)

    def _build_switching(self, obj, stream, context, path) -> t.Any:
        branch, switched = self._get_logged_branch(obj, context)
        if not switched:
            return self._build_branch(branch, obj, stream, context, path)

        # keep the data if possible
        error: Exception | None = None
        if not isinstance(obj, NoneWithGuiMetadata):
            log = get_branch_log()
            log_state = log.get_state() if log is not None else None
            try:
                return try_build(
                    lambda s: self._build_branch(branch, obj, s, context, path),
                    stream,
                    path,
                    lambda s, offset: self._check_data_is_kept(branch, obj, s, offset, context, path),
                )
            except (cs.StopFieldError, cs.ExplicitError):
                raise
            except Exception as e:
                if log is not None and log_state is not None:
                    log.restore_state(log_state)
                error = e

        def check_overwritten_data(temp_stream: io.BytesIO, offset: int) -> None:
            # eg. by a `Pointer` with a default offset
            if isinstance(temp_stream, TempStream) and temp_stream.has_changed_previous_data():
                raise BranchSwitchError("other data would be overwritten", path=path)

        try:
            return try_build(
                lambda s: self._build_branch(branch, DEFAULT, s, context, path),
                stream,
                path,
                check_overwritten_data,
            )
        except (cs.StopFieldError, cs.ExplicitError):
            raise
        except Exception as e:
            raise BranchSwitchError(
                f"the object does not fit to the new branch and no default object can be created: {e}",
                path=path,
            ) from (error or e)

    def _check_data_is_kept(self, branch, obj, stream: io.BytesIO, offset: int, context, path) -> None:
        """Parse the built data again, to be sure that the new branch has not misinterpreted the object"""
        from construct_editor.core.obj_compare import is_data_kept

        end = stream.tell()
        stream.seek(offset)
        with use_branch_log(None):
            new_obj = branch._parsereport(stream, context, path)
        if stream.tell() != end or not is_data_kept(obj, new_obj):
            raise BranchSwitchError("the object cannot be converted", path=path)


def _is_plain_dataclass_struct(constr: t.Any) -> bool:
    """Check for a `DataclassStruct` that is not customized by a subclass"""
    return isinstance(constr, cst.DataclassStruct) and type(constr)._build is cst.DataclassStruct._build


def _update_dataclass(obj: t.Any, old_fields: t.Dict[str, t.Any], new_fields: t.Any) -> t.Any:
    """Create a copy of the dataclass object, if the build has changed some fields (eg. `cs.Computed`)"""
    changed = {name: new_fields[name] for name in old_fields if new_fields.get(name) is not old_fields[name]}
    if len(changed) == 0:
        return obj
    obj = copy.copy(obj)
    for name, value in changed.items():
        object.__setattr__(obj, name, value)
    return obj


# Constructs that return their input while building, and not the really built value
_RETURN_INPUT = (cs.Select, cs.Tunnel, cs.Restreamed)

# Constructs that pass the object to subcons, which are surrounded with `IncludeGuiMetaData`
_DEFAULT_PASSTHROUGH = (
    cs.Padded,
    cs.Aligned,
    cs.Pointer,
    cs.Transformed,
    cs.Prefixed,
    cs.FixedSized,
    cs.NullStripped,
    cs.NullTerminated,
    cs.FocusedSeq,
)


# #############################################################################
def include_metadata(
    constr: cs.Construct[t.Any, t.Any], bitwise: bool = False
) -> cs.Construct[t.Any, t.Any]:
    """
    Surrond all named entries of a construct with offsets, so that
    we know the offset in the byte-stream and the length
    """

    # Simple Constructs #######################################################
    if isinstance(
        constr,
        (
            cs.BytesInteger,
            cs.BitsInteger,
            cs.Bytes,
            cs.FormatField,
            cs.BytesInteger,
            cs.BitsInteger,
            cs.Computed,
            cs.Check,
            cs.StopIf,
            cst.TEnum,
            cs.Enum,
            cs.FlagsEnum,
            cs.TimestampAdapter,
            cs.Seek,
        ),
    ):
        return IncludeGuiMetaData(constr, bitwise)

    # Bitwiese Construct ######################################################
    elif (
        isinstance(constr, (cs.Restreamed))
        and (constr.decoder is cs.bytes2bits)
        and (constr.encoder is cs.bits2bytes)
    ) or (
        isinstance(constr, (cs.Transformed))
        and (constr.decodefunc is cs.bytes2bits)
        and (constr.encodefunc is cs.bits2bytes)
    ):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        constr.subcon = include_metadata(constr.subcon, bitwise=True)
        return IncludeGuiMetaData(constr, bitwise)

    # Subconstructs ###########################################################
    elif isinstance(
        constr,
        (
            cs.Const,
            cs.Rebuild,
            cs.Default,
            cs.Padded,
            cs.Aligned,
            cs.Pointer,
            cs.Peek,
            cst.DataclassStruct,
            cs.Array,
            cs.GreedyRange,
            cs.Restreamed,
            cs.Transformed,
            cs.Tunnel,
            cs.Prefixed,
            cs.FixedSized,
            cs.NullStripped,
            cs.NullTerminated,
            *custom_subconstructs,
        ),
    ):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        constr.subcon = include_metadata(constr.subcon, bitwise)  # type: ignore
        return IncludeGuiMetaData(constr, bitwise)

    # Struct ##################################################################
    elif isinstance(constr, cs.Struct):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        new_subcons = []
        for subcon in constr.subcons:
            new_subcons.append(include_metadata(subcon, bitwise))
        constr.subcons = new_subcons
        constr._subcons = cs.Container((sc.name,sc) for sc in constr.subcons if sc.name)
        return IncludeGuiMetaData(constr, bitwise)

    # FocusedSeq ##############################################################
    elif isinstance(constr, cs.FocusedSeq):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        new_subcons = []
        for subcon in constr.subcons:
            new_subcons.append(include_metadata(subcon, bitwise))
        constr.subcons = new_subcons
        constr._subcons = cs.Container((sc.name,sc) for sc in constr.subcons if sc.name)
        return IncludeGuiMetaData(constr, bitwise)

    # Select ##################################################################
    elif isinstance(constr, cs.Select):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        new_subcons = []
        for subcon in constr.subcons:
            new_subcons.append(include_metadata(subcon, bitwise))
        constr.subcons = new_subcons
        return IncludeGuiMetaData(constr, bitwise)

    # IfThenElse ##############################################################
    elif isinstance(constr, cs.IfThenElse):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        constr.thensubcon = include_metadata(constr.thensubcon, bitwise)
        constr.elsesubcon = include_metadata(constr.elsesubcon, bitwise)
        return IncludeGuiMetaDataConditional(constr, bitwise)

    # Switch ##################################################################
    elif isinstance(constr, cs.Switch):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        new_cases = {}
        for key, subcon in constr.cases.items():
            new_cases[key] = include_metadata(subcon, bitwise)
        constr.cases = new_cases
        if constr.default is not None:  # type: ignore[reportUnnecessaryComparison]
            constr.default = include_metadata(constr.default, bitwise)
        return IncludeGuiMetaDataConditional(constr, bitwise)

    # Checksum #################################################################
    elif isinstance(constr, cs.Checksum):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        constr.checksumfield = include_metadata(constr.checksumfield, bitwise)
        return IncludeGuiMetaData(constr, bitwise)

    # Renamed #################################################################
    elif isinstance(constr, cs.Renamed):
        constr = copy.copy(constr)  # constr is modified, so we have to make a copy
        constr.subcon = include_metadata(constr.subcon, bitwise)  # type: ignore
        return constr

    # Misc ####################################################################
    elif isinstance(
        constr,
        (
            cs.ExprAdapter,
            cs.Adapter,
            type(cs.GreedyBytes),
            type(cs.VarInt),
            type(cs.ZigZag),
            type(cs.Flag),
            type(cs.Index),
            type(cs.Error),
            type(cs.Pickled),
            type(cs.Numpy),
            type(cs.Tell),
            type(cs.Pass),
            type(cs.Terminated),
        ),
    ):
        return IncludeGuiMetaData(constr, bitwise)

    # TODO:
    # # Grouping:
    # - Sequence
    # - Union
    # - LazyStruct

    # # Grouping lists:
    # - Array
    # - GreedyRange
    # - RepeatUntil

    # # Special:
    # - Pointer
    # - RawCopy
    # - Restreamed
    # - Transformed
    # - RestreamData
    raise ValueError(f"construct of type '{constr}' is not supported")


custom_subconstructs: t.List[t.Type[cst.Subconstruct[t.Any, t.Any, t.Any, t.Any]]] = []
