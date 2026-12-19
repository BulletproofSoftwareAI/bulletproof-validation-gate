"""Verdict: the framework-neutral output of the core.

Policies return a Verdict; ``combine`` merges several into one; each
framework's adapter renders the result natively. Its JSON shape is
``schemas/verdict.v1.schema.json``.
"""

from __future__ import annotations

from enum import Enum

from .events import EventKind, SchemaError, _copy_json, _Frozen, _optional_str, _require_dict, _require_enum
from .events import _require_object, _require_str

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Optional, Sequence


class Decision(str, Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"
    MODIFY = "modify"
    CONTINUE = "continue"


class Enforcement(str, Enum):
    BLOCKING = "blocking"
    ADVISORY = "advisory"
    GATEWAY = "gateway"
    UNAVAILABLE = "unavailable"


_VERDICT_FIELDS = (
    "decision",
    "reason",
    "updated_input",
    "context",
    "notice",
    "enforcement",
    "degraded",
    "policy",
)


class Verdict(_Frozen):
    __slots__ = (
        "decision",
        "reason",
        "updated_input",
        "context",
        "notice",
        "enforcement",
        "degraded",
        "policy",
    )
    __match_args__ = __slots__

    decision: Decision
    reason: str
    updated_input: Optional[dict]
    context: Optional[str]
    notice: Optional[str]
    enforcement: Enforcement
    degraded: bool
    policy: str

    def __init__(
        self,
        decision: Decision,
        reason: str = "",
        updated_input: Optional[dict] = None,
        context: Optional[str] = None,
        notice: Optional[str] = None,
        enforcement: Enforcement = Enforcement.BLOCKING,
        degraded: bool = False,
        policy: str = "",
    ) -> None:
        self._init(decision, reason, updated_input, context, notice, enforcement, degraded, policy)

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "reason": self.reason,
            "updated_input": _copy_json(self.updated_input),
            "context": self.context,
            "notice": self.notice,
            "enforcement": self.enforcement.value,
            "degraded": self.degraded,
            "policy": self.policy,
        }

    @classmethod
    def from_dict(cls, d: Any) -> "Verdict":
        _require_object(d, "verdict", _VERDICT_FIELDS, ("decision",))
        updated_input = d.get("updated_input")
        if updated_input is not None:
            updated_input = _copy_json(_require_dict(updated_input, "updated_input"))
        degraded = d.get("degraded", False)
        if not isinstance(degraded, bool):
            raise SchemaError("degraded must be a boolean")
        return cls(
            decision=_require_enum(Decision, d["decision"], "decision"),
            reason=_require_str(d.get("reason", ""), "reason"),
            updated_input=updated_input,
            context=_optional_str(d.get("context"), "context"),
            notice=_optional_str(d.get("notice"), "notice"),
            enforcement=_require_enum(
                Enforcement, d.get("enforcement", Enforcement.BLOCKING.value), "enforcement"
            ),
            degraded=degraded,
            policy=_require_str(d.get("policy", ""), "policy"),
        )


ALLOW = Verdict(Decision.ALLOW)

# Higher rank wins: deny > continue > ask > modify > allow.
_RANK = {
    Decision.ALLOW: 0,
    Decision.MODIFY: 1,
    Decision.ASK: 2,
    Decision.CONTINUE: 3,
    Decision.DENY: 4,
}


_TOOL_KINDS = frozenset((EventKind.PRE_TOOL, EventKind.POST_TOOL))


def combine(verdicts: Sequence[Verdict], *, kind: Optional[EventKind] = None) -> Verdict:
    """Return the verdict with the highest-ranked decision.

    Precedence is ``deny > continue > ask > modify > allow``. Among verdicts
    at the top rank, the first one wins. An empty sequence gives ``ALLOW``.

    ``kind`` is the kind of the event the verdicts answer. For a tool event
    (``pre_tool`` or ``post_tool``), ``continue`` has no meaning, so it ranks
    as ``allow``: it never outranks or cancels ``deny``, ``ask`` or
    ``modify``, and an ``allow`` wins over it at that rank. Without ``kind``,
    or for any other kind, the precedence above applies unchanged.
    """
    tool = kind in _TOOL_KINDS

    def rank(v: Verdict) -> tuple:
        if tool and v.decision == Decision.CONTINUE:
            return (0, 0)
        return (_RANK[v.decision], 1)

    best = None
    for v in verdicts:
        if best is None or rank(v) > rank(best):
            best = v
    return ALLOW if best is None else best
