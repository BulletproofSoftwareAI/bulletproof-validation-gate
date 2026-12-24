"""Claude Code adapter: translation only.

``to_core_event`` turns a Claude Code hook payload into a ``CoreEvent``;
``to_native_payload`` is its inverse; ``render`` writes a ``Verdict`` as the
hook's stdout and exit code. No policy runs here.

Rendering is byte-exact with the governance guards: the same dict key order
and the ``json.dumps`` defaults (``ensure_ascii=True``, default separators),
followed by the newline ``print()`` adds.
"""

from __future__ import annotations

import json

from .. import __version__
from ..events import CoreEvent, EventKind, SchemaError, ToolCategory, ToolRef
from ..events import _copy_json, _optional_str, _require_dict, _require_str
from ..verdict import Decision, Verdict

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, Dict, Optional, Tuple

FRAMEWORK = "claude_code"
ADAPTER_VERSION = __version__

# The block's reason when the verdict has none: Claude Code needs a string there.
STOP_BLOCK_REASON = "Bulletproof: a policy refused this stop"
_STOP_HOOKS = ("Stop", "SubagentStop")

TOOL_CATEGORIES: Dict[str, ToolCategory] = {
    "Bash": ToolCategory.SHELL,
    "Monitor": ToolCategory.SHELL,
    "Write": ToolCategory.FILE_WRITE,
    "Edit": ToolCategory.FILE_EDIT,
    "MultiEdit": ToolCategory.FILE_EDIT,
    "NotebookEdit": ToolCategory.FILE_EDIT,
    "Read": ToolCategory.FILE_READ,
    "WebFetch": ToolCategory.WEB,
    "WebSearch": ToolCategory.WEB,
}

HOOK_KINDS: Dict[str, EventKind] = {
    "PreToolUse": EventKind.PRE_TOOL,
    "PostToolUse": EventKind.POST_TOOL,
    "UserPromptSubmit": EventKind.PROMPT,
    "SessionStart": EventKind.SESSION_START,
    "Stop": EventKind.STOP,
    "SubagentStop": EventKind.SUBAGENT_STOP,
}

_TOOL_KINDS = (EventKind.PRE_TOOL, EventKind.POST_TOOL)
_STOP_KINDS = (EventKind.STOP, EventKind.SUBAGENT_STOP)


def category_for(tool_name: str) -> ToolCategory:
    """Map a Claude Code tool name to its category.

    Known names come from ``TOOL_CATEGORIES``; an ``mcp__`` prefix is ``mcp``;
    anything else is ``other``.
    """
    category = TOOL_CATEGORIES.get(tool_name)
    if category is not None:
        return category
    if tool_name.startswith("mcp__"):
        return ToolCategory.MCP
    return ToolCategory.OTHER


def _hook_kind(hook_event: Any) -> EventKind:
    if not isinstance(hook_event, str) or hook_event not in HOOK_KINDS:
        raise SchemaError("unknown hook event %r" % (hook_event,))
    return HOOK_KINDS[hook_event]


def _lenient_id(v: Any) -> Optional[str]:
    """An optional id: a string as is, an int as its decimal string, anything else None."""
    if isinstance(v, str):
        return v
    if isinstance(v, int) and not isinstance(v, bool):
        try:
            return str(v)
        except ValueError:  # beyond the int-to-str digit limit
            return None
    return None


def to_core_event(payload: dict, hook_event: str) -> CoreEvent:
    """Translate a Claude Code hook payload into a ``CoreEvent``.

    ``hook_event`` decides the kind. Fields read: ``session_id``,
    ``tool_use_id``, ``agent_id``; for PreToolUse and PostToolUse
    ``tool_name`` (required) and ``tool_input``, plus ``tool_response``
    as ``result`` on PostToolUse; for Stop and SubagentStop
    ``last_assistant_message`` as ``claim``; for Stop also ``transcript_path``,
    whose current turn becomes ``evidence`` (``claude_code_transcript``; an
    unreadable transcript gives none). Every other key is ignored.

    The three ids are lenient, because no guard reads them and a bad id must
    not stop a guard from seeing the call: an int becomes its decimal
    string, and any other non-string becomes None (``""`` for
    ``session_id``, which is also what an absent one gives). A missing, null
    or otherwise empty ``tool_input`` is an empty input (``{}``), as every
    governance guard reads it (``payload.get("tool_input") or {}``): a schema
    error passes the call, which would turn the destructive-action guard's
    refusal of a destructive tool name into a pass. Any other malformed input,
    including ``tool_name`` and a non-empty ``tool_input`` that is not an
    object, raises ``SchemaError``.
    """
    kind = _hook_kind(hook_event)
    if not isinstance(payload, dict):
        raise SchemaError("payload must be an object")

    tool = None
    result = None
    claim = None
    if kind in _TOOL_KINDS:
        if "tool_name" not in payload:
            raise SchemaError("payload is missing keys: tool_name")
        name = _require_str(payload["tool_name"], "tool_name")
        tool_input = _require_dict(payload.get("tool_input") or {}, "tool_input")
        tool = ToolRef(name=name, category=category_for(name), input=_copy_json(tool_input))
        if kind == EventKind.POST_TOOL:
            result = _copy_json(payload.get("tool_response"))
    evidence = ()
    if kind in _STOP_KINDS:
        claim = _optional_str(payload.get("last_assistant_message"), "last_assistant_message")
    if kind == EventKind.STOP:
        from .claude_code_transcript import turn_evidence  # only a Stop reads the transcript

        evidence = turn_evidence(payload.get("transcript_path"))

    return CoreEvent(
        kind=kind,
        session_id=_lenient_id(payload.get("session_id")) or "",
        framework=FRAMEWORK,
        adapter_version=ADAPTER_VERSION,
        tool_use_id=_lenient_id(payload.get("tool_use_id")),
        agent_id=_lenient_id(payload.get("agent_id")),
        tool=tool,
        result=result,
        claim=claim,
        evidence=evidence,
    )


def to_native_payload(event: CoreEvent, hook_event: str) -> dict:
    """Build the Claude Code hook payload that ``to_core_event`` maps back to ``event``.

    Used by the conformance driver. Fields Claude Code does not send
    (``build_id``, ``parent_agent_id``, ``evidence``) are not carried, and
    ``framework`` and ``adapter_version`` come back as this adapter's own.
    Only PreToolUse and PostToolUse payloads carry the tool: Stop and
    SubagentStop payloads carry no ``tool`` or ``tool_use_id``, so an
    event's ``tool`` and ``tool_use_id`` are dropped for those hooks.
    Raises ``SchemaError`` if ``hook_event`` is unknown or is not ``event``'s kind.
    """
    kind = _hook_kind(hook_event)
    if event.kind != kind:
        raise SchemaError("hook event %s does not carry kind %s" % (hook_event, event.kind.value))

    payload = {"session_id": event.session_id, "hook_event_name": hook_event}
    if event.agent_id is not None:
        payload["agent_id"] = event.agent_id
    if kind in _TOOL_KINDS:
        if event.tool is None:
            raise SchemaError("%s event has no tool" % event.kind.value)
        payload["tool_name"] = event.tool.name
        payload["tool_input"] = _copy_json(event.tool.input)
        if event.tool_use_id is not None:
            payload["tool_use_id"] = event.tool_use_id
        if kind == EventKind.POST_TOOL:
            payload["tool_response"] = _copy_json(event.result)
    elif kind in _STOP_KINDS:
        if event.claim is not None:
            payload["last_assistant_message"] = event.claim
    return payload


def render(verdict: Verdict, hook_event: str) -> Tuple[str, int]:
    """Render ``verdict`` as Claude Code hook output: ``(stdout, exit_code)``.

    - allow: ``("", 0)``; with a ``notice``, ``{"systemMessage": <notice>}``
      (a line for the person at the terminal, no decision).
    - deny or ask: ``hookSpecificOutput`` with ``hookEventName``,
      ``permissionDecision`` and ``permissionDecisionReason``, in that order,
      then ``systemMessage`` when ``notice`` is set, except on ``Stop`` and
      ``SubagentStop``.
    - every verdict but allow on ``Stop`` or ``SubagentStop``:
      ``{"decision": "block", "reason": <reason>}``, the Stop-hook block that
      keeps the agent working. At a stop only allow lets the agent stop: a
      stop hook has no ask form, continue means "keep working", and a modify
      has no meaning there. The reason is ``STOP_BLOCK_REASON`` when the
      verdict's is not a non-empty string.
    - modify: ``hookSpecificOutput`` with ``hookEventName`` and
      ``updatedInput``, then ``systemMessage`` when ``notice`` is set. There
      is no ``permissionDecision`` key, so the call still goes through Claude
      Code's normal permission flow.

    The exit code is always 0. Raises ``ValueError`` for an unknown
    ``hook_event``, and, on any hook but the two stop hooks, for a modify
    verdict without ``updated_input`` or a ``continue`` verdict.
    """
    if not isinstance(hook_event, str) or hook_event not in HOOK_KINDS:
        raise ValueError("unknown hook event %r" % (hook_event,))
    decision = verdict.decision
    if decision == Decision.ALLOW:
        if verdict.notice is None:
            return "", 0
        return _dumps({"systemMessage": verdict.notice}) + "\n", 0
    if hook_event in _STOP_HOOKS:
        reason = verdict.reason
        out = {"decision": "block", "reason": reason if isinstance(reason, str) and reason else STOP_BLOCK_REASON}
    elif decision in (Decision.DENY, Decision.ASK):
        out = {
            "hookSpecificOutput": {
                "hookEventName": hook_event,
                "permissionDecision": decision.value,
                "permissionDecisionReason": verdict.reason,
            }
        }
        if verdict.notice is not None:
            out["systemMessage"] = verdict.notice
    elif decision == Decision.MODIFY:
        if verdict.updated_input is None:
            raise ValueError("a modify verdict needs updated_input")
        out = {
            "hookSpecificOutput": {
                "hookEventName": hook_event,
                "updatedInput": verdict.updated_input,
            }
        }
        if verdict.notice is not None:
            out["systemMessage"] = verdict.notice
    else:
        raise ValueError("the Claude Code adapter does not render %r verdicts" % decision.value)
    return _dumps(out) + "\n", 0


def _dumps(obj: Any) -> str:
    """``json.dumps(obj)``; past its recursion limit, the same text built iteratively."""
    try:
        return json.dumps(obj)
    except RecursionError:
        return _dumps_iterative(obj)


def _float_text(f: float) -> str:
    if f != f:
        return "NaN"
    if f == float("inf"):
        return "Infinity"
    if f == float("-inf"):
        return "-Infinity"
    return float.__repr__(f)


def _key_text(key: Any) -> str:
    if isinstance(key, str):
        return key
    if isinstance(key, float):
        return _float_text(key)
    if key is True:
        return "true"
    if key is False:
        return "false"
    if key is None:
        return "null"
    if isinstance(key, int):
        return int.__repr__(key)
    raise TypeError("keys must be str, int, float, bool or None, not %s" % type(key).__name__)


def _dumps_iterative(obj: Any) -> str:
    """What ``json.dumps(obj)`` returns with its defaults, using an explicit stack.

    The same type checks in the same order as the encoder, the same
    ``ensure_ascii`` string escaping, ``NaN``/``Infinity`` floats, key
    conversion, ``", "`` and ``": "`` separators, and the same errors: a
    ``ValueError`` on a circular reference, a ``TypeError`` on a value or key
    JSON cannot hold.
    """
    from json.encoder import encode_basestring_ascii

    parts = []
    stack = []
    open_ids = set()

    def put(x: Any) -> None:
        if isinstance(x, str):
            parts.append(encode_basestring_ascii(x))
        elif x is None:
            parts.append("null")
        elif x is True:
            parts.append("true")
        elif x is False:
            parts.append("false")
        elif isinstance(x, int):
            parts.append(int.__repr__(x))
        elif isinstance(x, float):
            parts.append(_float_text(x))
        elif isinstance(x, (list, tuple, dict)):
            is_dict = isinstance(x, dict)
            if not x:
                parts.append("{}" if is_dict else "[]")
                return
            if id(x) in open_ids:
                raise ValueError("Circular reference detected")
            open_ids.add(id(x))
            parts.append("{" if is_dict else "[")
            stack.append((iter(x.items()) if is_dict else iter(x), is_dict, id(x), [True]))
        else:
            raise TypeError("Object of type %s is not JSON serializable" % type(x).__name__)

    put(obj)
    while stack:
        items, is_dict, marker, first = stack[-1]
        for item in items:
            if first[0]:
                first[0] = False
            else:
                parts.append(", ")
            if is_dict:
                key, item = item
                parts.append(encode_basestring_ascii(_key_text(key)))
                parts.append(": ")
            put(item)
            break
        else:
            stack.pop()
            open_ids.discard(marker)
            parts.append("}" if is_dict else "]")
    return "".join(parts)
