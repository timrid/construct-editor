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
    BranchSwitchError,
    build_default_value,
    get_branch_log,
    try_build,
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
        obj = self.subcon._parsereport(stream, context, path)  # type: ignore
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

        return add_gui_metadata(obj, gui_metadata)

    def _build(self, obj, stream, context, path) -> t.Any:
        log = get_branch_log()
        log_state = log.get_state() if log is not None else None
        try:
            if obj is DEFAULT:
                buildret = self._build_default(stream, context, path)
            else:
                buildret = self._build_obj(obj, stream, context, path)
        except Exception:
            # The error may be caught by a parent (eg. `cs.Select`)
            if log is not None and log_state is not None:
                log.restore_state(log_state)
            raise

        # The return value is used in the context of the following constructs.
        # So it has to be the really built value (eg. the new value of a
        # `cs.Computed`) and not the maybe outdated one of `obj`.
        if buildret is None and obj is not DEFAULT:
            return obj
        return buildret

    def _build_obj(self, obj, stream, context, path) -> t.Any:
        constr = self.subcon
        if isinstance(constr, cst.DataclassStruct):
            fields = constr._encode(obj, context, path)  # type: ignore
            buildret = constr.subcon._build(fields, stream, context, path)  # type: ignore
            return _update_dataclass(obj, fields, buildret)
        return constr._build(obj, stream, context, path)

    def _build_default(self, stream, context, path) -> t.Any:
        """Build the default value of this construct, because there is no object available"""
        constr: t.Any = self.subcon

        if isinstance(constr, cst.DataclassStruct):
            return constr.subcon._build(DEFAULT, stream, context, path)  # type: ignore
        elif isinstance(constr, cs.Struct):
            fields = cs.Container((sc.name, DEFAULT) for sc in constr.subcons if sc.name)
            return constr._build(fields, stream, context, path)
        elif isinstance(constr, cs.Array):
            count = cs.evaluate(constr.count, context)
            return constr._build([DEFAULT] * count, stream, context, path)
        elif isinstance(constr, cs.GreedyRange):
            return constr._build([], stream, context, path)
        elif isinstance(constr, cs.Peek):
            return None
        elif isinstance(constr, cs.Rebuild):
            try:
                return try_build(lambda s: constr._build(None, s, context, path), stream, path)
            except Exception:
                # the value may depend on objects that are not available yet
                return constr.subcon._build(DEFAULT, stream, context, path)
        elif isinstance(constr, (cs.Const, cs.Default)):
            return constr._build(None, stream, context, path)
        elif isinstance(constr, (*_DEFAULT_PASSTHROUGH, *custom_subconstructs)):
            return constr._build(DEFAULT, stream, context, path)
        else:
            return build_default_value(constr, stream, context, path)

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

    def _parse(self, stream, context, path):
        branch = self._get_branch(context)
        log = get_branch_log()
        if log is not None:
            log.add(branch)

        obj = super()._parse(stream, context, path)
        metadata = get_gui_metadata(obj)
        if metadata is not None:
            metadata["branch"] = branch
        return obj

    def _get_parsed_branch(self, obj: t.Any) -> t.Any | None:
        """Get the branch that was used for parsing the object (or None if it is unknown)"""
        metadata = get_gui_metadata(obj)
        while metadata is not None:
            if metadata["construct"] is self.subcon:
                return metadata.get("branch")
            metadata = metadata["child_gui_metadata"]
        return None

    def _build_default(self, stream, context, path) -> t.Any:
        branch = self._get_branch(context)
        log = get_branch_log()
        if log is not None:
            log.add(branch)
        return branch._build(DEFAULT, stream, context, path)

    def _build_obj(self, obj, stream, context, path) -> t.Any:
        branch = self._get_branch(context)
        parsed_branch = self._get_parsed_branch(obj)
        switched = (parsed_branch is not None) and (parsed_branch is not branch)

        log = get_branch_log()
        if log is not None:
            log.add(branch, switched)

        if not switched:
            return branch._build(obj, stream, context, path)

        # keep the data if possible
        error: Exception | None = None
        if not isinstance(obj, NoneWithGuiMetadata):
            try:
                return try_build(lambda s: branch._build(obj, s, context, path), stream, path)
            except (cs.StopFieldError, cs.ExplicitError):
                raise
            except Exception as e:
                error = e

        try:
            return try_build(
                lambda s: branch._build(DEFAULT, s, context, path),
                stream,
                path,
                forbid_writes_before=True,
            )
        except (cs.StopFieldError, cs.ExplicitError):
            raise
        except Exception as e:
            raise BranchSwitchError(
                f"the object does not fit to the new branch and no default object can be created: {e}",
                path=path,
            ) from (error or e)


def _update_dataclass(obj: t.Any, old_fields: t.Dict[str, t.Any], new_fields: t.Any) -> t.Any:
    """Create a copy of the dataclass object, if the build has changed some fields (eg. `cs.Computed`)"""
    changed = {name: new_fields[name] for name in old_fields if new_fields.get(name) is not old_fields[name]}
    if len(changed) == 0:
        return obj
    obj = copy.copy(obj)
    for name, value in changed.items():
        object.__setattr__(obj, name, value)
    return obj


# Constructs that pass the object to subcons, which are surrounded with `IncludeGuiMetaData`
_DEFAULT_PASSTHROUGH = (
    cs.Padded,
    cs.Aligned,
    cs.Pointer,
    cs.Restreamed,
    cs.Transformed,
    cs.Tunnel,
    cs.Prefixed,
    cs.FixedSized,
    cs.NullStripped,
    cs.NullTerminated,
    cs.FocusedSeq,
    cs.Select,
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
