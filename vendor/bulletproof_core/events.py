"""CoreEvent: the framework-neutral input to the core.

A CoreEvent is an in-process type, not a wire format. When it leaves the
process it travels as the ``payload`` of an events/v1 event (see
``to_events_v1``). Its JSON shape is ``schemas/core-event.v1.schema.json``.

The core types (``ToolRef``, ``ToolRecord``, ``CoreEvent`` here, ``Verdict``,
``CapabilityManifest`` and ``PolicyContext``) were frozen dataclasses. They
are now plain ``__slots__`` classes on ``_Frozen``, because importing
``dataclasses`` (with ``inspect``) and ``typing`` cost every hook call about
24 ms of start-up on CPython 3.9.6 (``-X importtime``: 19.0 + 4.9 ms,
``before_import_cut`` in ``bench/baseline.json``). Constructors, defaults,
attributes, equality, hashing, repr, copy, pickling and
``to_dict``/``from_dict`` are unchanged, and assignment still raises
``FrozenInstanceError`` (an ``AttributeError``). The accepted differences:

- ``dataclasses.replace``, ``asdict``, ``fields`` and ``is_dataclass`` do not
  apply to them (``_replace`` is the internal stand-in for ``replace``);
  ``vars()`` and weak references do not either (no ``__dict__``).
- Pickles made by earlier versions do not load. The package is 0.x and
  unreleased, and nothing persists these objects.
- Annotations are strings (``from __future__ import annotations``) naming
  ``typing`` names imported only under ``TYPE_CHECKING``, so
  ``typing.get_type_hints`` raises ``NameError`` on them.
- ``Policy`` (``policies.base``) is a plain base class, not a
  ``typing.Protocol``: a policy need not subclass it.
"""

from __future__ import annotations

from enum import Enum

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Optional, Sequence, Tuple

EVIDENCE_CAP_PER_RESULT = 65536
EVIDENCE_CAP_TOTAL = 2097152

EVENTS_V1_CATEGORY = "bulletproof.core_event"


class SchemaError(ValueError):
    """Input does not match the shape the core expects."""


class FrozenInstanceError(AttributeError):
    """A field of a frozen core type was assigned or deleted.

    The counterpart of ``dataclasses.FrozenInstanceError``, defined here so
    that ``dataclasses`` is never imported; ``except AttributeError`` catches it.
    """


class _Frozen:
    """A frozen dataclass's value semantics, without importing ``dataclasses``.

    A subclass names its fields, in order, in ``__slots__`` and sets them in
    its ``__init__`` with ``_init``. Instances of the same class compare equal
    when their fields do, hash as the tuple of their fields, repr as
    ``Class(field=value, ...)``, copy and pickle by their fields, and raise
    ``FrozenInstanceError`` on assignment or deletion.
    """

    __slots__ = ()

    def _init(self, *values: Any) -> None:
        for name, value in zip(self.__slots__, values):
            object.__setattr__(self, name, value)

    def _values(self) -> tuple:
        return tuple(getattr(self, name) for name in self.__slots__)

    def __eq__(self, other: Any) -> Any:
        if other.__class__ is self.__class__:
            return self._values() == other._values()
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._values())

    def __repr__(self) -> str:
        return "%s(%s)" % (
            self.__class__.__qualname__,
            ", ".join("%s=%r" % (name, getattr(self, name)) for name in self.__slots__),
        )

    def __setattr__(self, name: str, value: Any) -> None:
        raise FrozenInstanceError("cannot assign to field %r" % name)

    def __delattr__(self, name: str) -> None:
        raise FrozenInstanceError("cannot delete field %r" % name)

    def __reduce__(self) -> tuple:
        return (self.__class__, self._values())


def _replace(obj: Any, **changes: Any) -> Any:
    """``dataclasses.replace`` for a ``_Frozen`` instance: a copy with ``changes`` applied."""
    values = {name: getattr(obj, name) for name in obj.__slots__}
    values.update(changes)
    return obj.__class__(**values)


class EventKind(str, Enum):
    SESSION_START = "session_start"
    PROMPT = "prompt"
    PRE_TOOL = "pre_tool"
    POST_TOOL = "post_tool"
    STOP = "stop"
    SUBAGENT_STOP = "subagent_stop"


class ToolCategory(str, Enum):
    SHELL = "shell"
    FILE_WRITE = "file_write"
    FILE_READ = "file_read"
    FILE_EDIT = "file_edit"
    MCP = "mcp"
    WEB = "web"
    MEMORY = "memory"
    OTHER = "other"


class ToolRef(_Frozen):
    __slots__ = ("name", "category", "input")
    __match_args__ = __slots__

    name: str
    category: ToolCategory
    input: dict

    def __init__(self, name: str, category: ToolCategory, input: dict) -> None:
        self._init(name, category, input)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "category": self.category.value,
            "input": _copy_json(self.input),
        }

    @classmethod
    def from_dict(cls, d: Any) -> "ToolRef":
        _require_object(d, "tool", ("name", "category", "input"), ("name", "category", "input"))
        return cls(
            name=_require_str(d["name"], "tool.name"),
            category=_require_enum(ToolCategory, d["category"], "tool.category"),
            input=_copy_json(_require_dict(d["input"], "tool.input")),
        )


class ToolRecord(_Frozen):
    __slots__ = ("seq", "category", "name", "input", "output", "exit_status", "ts")
    __match_args__ = __slots__

    seq: int
    category: ToolCategory
    name: str
    input: dict
    output: str
    exit_status: Optional[int]
    ts: str

    def __init__(
        self,
        seq: int,
        category: ToolCategory,
        name: str,
        input: dict,
        output: str,
        exit_status: Optional[int],
        ts: str,
    ) -> None:
        self._init(seq, category, name, input, output, exit_status, ts)

    def to_dict(self) -> dict:
        return {
            "seq": self.seq,
            "category": self.category.value,
            "name": self.name,
            "input": _copy_json(self.input),
            "output": self.output,
            "exit_status": self.exit_status,
            "ts": self.ts,
        }

    @classmethod
    def from_dict(cls, d: Any, where: str = "evidence[]") -> "ToolRecord":
        fields = ("seq", "category", "name", "input", "output", "exit_status", "ts")
        _require_object(d, where, fields, fields)
        exit_status = d["exit_status"]
        if exit_status is not None:
            exit_status = _require_int(exit_status, where + ".exit_status")
        return cls(
            seq=_require_int(d["seq"], where + ".seq"),
            category=_require_enum(ToolCategory, d["category"], where + ".category"),
            name=_require_str(d["name"], where + ".name"),
            input=_copy_json(_require_dict(d["input"], where + ".input")),
            output=_require_str(d["output"], where + ".output"),
            exit_status=exit_status,
            ts=_require_str(d["ts"], where + ".ts"),
        )


_EVENT_REQUIRED = ("kind", "session_id", "framework", "adapter_version")
_EVENT_FIELDS = _EVENT_REQUIRED + (
    "build_id",
    "tool_use_id",
    "agent_id",
    "parent_agent_id",
    "tool",
    "result",
    "claim",
    "evidence",
)


class CoreEvent(_Frozen):
    __slots__ = (
        "kind",
        "session_id",
        "framework",
        "adapter_version",
        "build_id",
        "tool_use_id",
        "agent_id",
        "parent_agent_id",
        "tool",
        "result",
        "claim",
        "evidence",
    )
    __match_args__ = __slots__

    kind: EventKind
    session_id: str
    framework: str
    adapter_version: str
    build_id: Optional[str]
    tool_use_id: Optional[str]
    agent_id: Optional[str]
    parent_agent_id: Optional[str]
    tool: Optional[ToolRef]
    result: Any
    claim: Optional[str]
    evidence: Tuple[ToolRecord, ...]

    def __init__(
        self,
        kind: EventKind,
        session_id: str,
        framework: str,
        adapter_version: str,
        build_id: Optional[str] = None,
        tool_use_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        parent_agent_id: Optional[str] = None,
        tool: Optional[ToolRef] = None,
        result: Any = None,
        claim: Optional[str] = None,
        evidence: Tuple[ToolRecord, ...] = (),
    ) -> None:
        self._init(
            kind,
            session_id,
            framework,
            adapter_version,
            build_id,
            tool_use_id,
            agent_id,
            parent_agent_id,
            tool,
            result,
            claim,
            evidence,
        )

    def to_dict(self) -> dict:
        return {
            "kind": self.kind.value,
            "session_id": self.session_id,
            "framework": self.framework,
            "adapter_version": self.adapter_version,
            "build_id": self.build_id,
            "tool_use_id": self.tool_use_id,
            "agent_id": self.agent_id,
            "parent_agent_id": self.parent_agent_id,
            "tool": None if self.tool is None else self.tool.to_dict(),
            "result": _copy_json(self.result),
            "claim": self.claim,
            "evidence": [r.to_dict() for r in self.evidence],
        }

    @classmethod
    def from_dict(cls, d: Any) -> "CoreEvent":
        _require_object(d, "event", _EVENT_FIELDS, _EVENT_REQUIRED)
        tool = d.get("tool")
        evidence = d.get("evidence", [])
        if not isinstance(evidence, list):
            raise SchemaError("evidence must be an array")
        return cls(
            kind=_require_enum(EventKind, d["kind"], "kind"),
            session_id=_require_str(d["session_id"], "session_id"),
            framework=_require_str(d["framework"], "framework"),
            adapter_version=_require_str(d["adapter_version"], "adapter_version"),
            build_id=_optional_str(d.get("build_id"), "build_id"),
            tool_use_id=_optional_str(d.get("tool_use_id"), "tool_use_id"),
            agent_id=_optional_str(d.get("agent_id"), "agent_id"),
            parent_agent_id=_optional_str(d.get("parent_agent_id"), "parent_agent_id"),
            tool=None if tool is None else ToolRef.from_dict(tool),
            result=_copy_json(d.get("result")),
            claim=_optional_str(d.get("claim"), "claim"),
            evidence=tuple(
                ToolRecord.from_dict(r, "evidence[%d]" % i) for i, r in enumerate(evidence)
            ),
        )


def to_events_v1(event: CoreEvent, source: str, timestamp: str) -> dict:
    """Wrap ``event`` as an events/v1 envelope with exactly six keys.

    ``correlation_id`` is ``event.session_id``, or None when that is empty:
    events/v1 allows a non-empty string or null, never ``""``.
    """
    return {
        "category": EVENTS_V1_CATEGORY,
        "type": event.kind.value,
        "payload": event.to_dict(),
        "source": source,
        "timestamp": timestamp,
        "correlation_id": event.session_id or None,
    }


def cap_evidence(records: Sequence[ToolRecord]) -> Tuple[ToolRecord, ...]:
    """Apply the evidence caps, keeping the newest records.

    Each ``output`` is cut to ``EVIDENCE_CAP_PER_RESULT`` UTF-8 bytes (its
    head is kept, never splitting a character). Records are then taken
    newest first (last in ``records``) while their capped outputs fit within
    ``EVIDENCE_CAP_TOTAL`` bytes; the first record that does not fit ends
    the walk, so everything older is dropped. The kept records are returned
    in their original order.
    """
    per_result = EVIDENCE_CAP_PER_RESULT
    total_cap = EVIDENCE_CAP_TOTAL
    kept = []
    total = 0
    for record in reversed(list(records)):
        encoded = record.output.encode("utf-8", "surrogatepass")
        if len(encoded) > per_result:
            cut = per_result
            while cut > 0 and (encoded[cut] & 0xC0) == 0x80:
                cut -= 1
            output = encoded[:cut].decode("utf-8", "surrogatepass")
            record = _replace(record, output=output)
            size = cut
        else:
            size = len(encoded)
        if total + size > total_cap:
            break
        total += size
        kept.append(record)
    kept.reverse()
    return tuple(kept)


_ATOMIC_TYPES = frozenset({str, int, float, bool, type(None)})


def _copy_json(v: Any) -> Any:
    """``copy.deepcopy(v)``, walking dicts and lists with an explicit stack.

    The JSON types (dict, list, str, int, float, bool, None, matched by exact
    type) never recurse, so anything ``json.loads`` accepted copies at any
    depth. As with ``deepcopy``, a container met twice (shared or cyclic) is
    copied once, and str, int, float, bool and None are returned as they are.
    Any other type goes to ``copy.deepcopy``, imported only then, sharing the
    same memo; its ``RecursionError`` becomes ``SchemaError("nesting too deep")``.
    """
    memo = {}
    stack = []

    def one(x: Any) -> Any:
        t = type(x)
        if t in _ATOMIC_TYPES:
            return x
        if t is dict or t is list:
            copied = memo.get(id(x), memo)
            if copied is memo:
                copied = {} if t is dict else []
                memo[id(x)] = copied
                stack.append((x, copied))
            return copied
        import copy  # here, not at the top: JSON values never need it

        try:
            return copy.deepcopy(x, memo)
        except RecursionError:
            raise SchemaError("nesting too deep") from None

    root = one(v)
    while stack:
        src, dst = stack.pop()
        if type(src) is dict:
            for key, item in src.items():
                dst[one(key)] = one(item)
        else:
            dst.extend([one(item) for item in src])
    return root


def _require_object(d: Any, where: str, allowed: Tuple[str, ...], required: Tuple[str, ...]) -> None:
    if not isinstance(d, dict):
        raise SchemaError("%s must be an object" % where)
    unknown = sorted(str(k) for k in d if k not in allowed)
    if unknown:
        raise SchemaError("%s has unknown keys: %s" % (where, ", ".join(unknown)))
    missing = [k for k in required if k not in d]
    if missing:
        raise SchemaError("%s is missing keys: %s" % (where, ", ".join(missing)))


def _require_str(v: Any, where: str) -> str:
    if not isinstance(v, str):
        raise SchemaError("%s must be a string" % where)
    return v


def _optional_str(v: Any, where: str) -> Optional[str]:
    return None if v is None else _require_str(v, where)


def _require_int(v: Any, where: str) -> int:
    # JSON Schema's "integer" accepts a whole-valued number such as 1.0.
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, bool) or not isinstance(v, int):
        raise SchemaError("%s must be an integer" % where)
    return v


def _require_dict(v: Any, where: str) -> dict:
    if not isinstance(v, dict):
        raise SchemaError("%s must be an object" % where)
    return v


def _require_enum(enum_cls: Any, v: Any, where: str) -> Any:
    if not isinstance(v, str):
        raise SchemaError("%s must be a string" % where)
    try:
        return enum_cls(v)
    except ValueError:
        raise SchemaError("%s has unknown value %r" % (where, v)) from None
