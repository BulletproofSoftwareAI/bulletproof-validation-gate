"""Claude Code session transcripts: the current turn's tool records, for the done-check.

Claude Code writes each session as JSONL (one entry per line). A Stop hook payload
names the file in ``transcript_path``. The done-check's evidence is every tool result
of the current turn: the entries after the last message the user typed. Stop-hook
feedback, harness-injected meta entries and tool-result carriers are not turn
boundaries.

``read_turn_entries`` and the entry helpers are ported unchanged from
bulletproof-validation-gate's ``completion_claim_gate.py`` (PR #16).
``records_from_entries`` turns the entries into ``ToolRecord``s in the order the
results arrived: each result is paired with the ``tool_use`` block that asked for it
earlier in the turn (an unpaired result has an empty name and input), and
``is_error: true`` becomes ``exit_status`` 1. ``transcript_tail`` is the excerpt a
judge is shown. Standard library only; nothing here raises on a bad file.
"""

from __future__ import annotations

import json
import os
import stat

from ..events import ToolRecord
from .claude_code import category_for

TYPE_CHECKING = False
if TYPE_CHECKING:
    from typing import Any, List, Tuple

__all__ = ["read_turn_entries", "records_from_entries", "refused_earlier_in_chain",
           "transcript_tail", "turn_evidence"]

EVIDENCE_TAIL_BYTES = 8 * 1024 * 1024    # read at most this much of the transcript's end
ENTRY_BUDGET, ENTRY_TAIL = 1000, 400
TAIL_ENTRIES = 40
TAIL_MAX_CHARS = 8000


BLOCK_TEXT_MAX_DEPTH = 8   # nested content deeper than this is not text a tool printed


def _block_text(block, depth: int = 0) -> str:
    if isinstance(block, str):
        return block
    if isinstance(block, dict) and depth < BLOCK_TEXT_MAX_DEPTH:
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            return block["text"]
        c = block.get("content")
        if isinstance(c, str):
            return c
        if isinstance(c, list):
            return "\n".join(_block_text(b, depth + 1) for b in c)
    return ""


def _entry_role(entry) -> str:
    msg = entry.get("message")
    if isinstance(msg, dict) and isinstance(msg.get("role"), str):
        return msg["role"]
    t = entry.get("type")
    return t if isinstance(t, str) else ""


def _entry_blocks(entry) -> list:
    msg = entry.get("message")
    if not isinstance(msg, dict):
        return []
    c = msg.get("content")
    if isinstance(c, str):
        return [{"type": "text", "text": c}]
    return [b for b in c if isinstance(b, dict)] if isinstance(c, list) else []


def _is_turn_boundary(entry) -> bool:
    """A genuine user message: what the user typed, not a tool result or an injection."""
    if entry.get("type") != "user" or _entry_role(entry) != "user":
        return False
    if entry.get("isCompactSummary"):
        return True
    if entry.get("isMeta"):
        return False
    blocks = _entry_blocks(entry)
    if not blocks or any(b.get("type") == "tool_result" for b in blocks):
        return False
    text = "\n".join(_block_text(b) for b in blocks if b.get("type") == "text")
    return not text.lstrip().startswith("Stop hook feedback:")


def _tail_lines(transcript_path) -> List[str]:
    """The complete lines in the last EVIDENCE_TAIL_BYTES of a regular file; [] for a
    FIFO, a device, an unreadable path or anything that is not a path. Opened
    non-blocking, so a FIFO cannot stall the hook. Never raises."""
    if not isinstance(transcript_path, str) or not transcript_path:
        return []
    try:
        fd = os.open(transcript_path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, ValueError):
        return []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return []
        start = max(0, st.st_size - EVIDENCE_TAIL_BYTES)
        os.lseek(fd, start, os.SEEK_SET)
        chunks, left = [], st.st_size - start
        while left > 0:
            b = os.read(fd, min(left, 1024 * 1024))
            if not b:
                break
            chunks.append(b)
            left -= len(b)
        raw = b"".join(chunks).decode("utf-8", errors="ignore")
    except OSError:
        return []
    finally:
        os.close(fd)
    lines = raw.splitlines()
    if start > 0 and lines:
        lines = lines[1:]   # the first line was cut by the tail window
    return lines


def read_turn_entries(transcript_path) -> list:
    """The transcript entries of the current turn (after the last genuine user message).

    Reads at most EVIDENCE_TAIL_BYTES from the end of a regular file; a FIFO, a device or
    an unreadable path gives []. Unparseable lines are skipped. Never raises."""
    lines = _tail_lines(transcript_path)
    entries = []
    for line in reversed(lines):
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                continue
            boundary = _is_turn_boundary(obj)
        except (ValueError, RecursionError, TypeError, AttributeError):
            continue
        if boundary:
            break
        if obj.get("type") in ("user", "assistant"):
            entries.append(obj)
    entries.reverse()
    return entries



def records_from_entries(entries) -> Tuple[ToolRecord, ...]:
    """The turn's tool results as ``ToolRecord``s, in transcript order.

    Only ``tool_result`` blocks in user entries become records; ``tool_use`` blocks in
    assistant entries name the tool and its input for the result that answers them.
    A ``tool_use`` id that cannot be a dict key raises ``TypeError``, as the
    validation-gate original did: its caller treats that as an internal error.
    """
    calls = {}
    records = []
    for entry in entries or []:
        role = _entry_role(entry)
        ts = entry.get("timestamp")
        ts = ts if isinstance(ts, str) else ""
        for b in _entry_blocks(entry):
            t = b.get("type")
            if role == "assistant" and t == "tool_use":
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                calls[b.get("id")] = (b.get("name") if isinstance(b.get("name"), str) else "", inp)
            elif role == "user" and t == "tool_result":
                name, inp = calls.get(b.get("tool_use_id"), ("", {}))
                records.append(ToolRecord(
                    seq=len(records), category=category_for(name), name=name, input=inp,
                    output=_block_text(b), exit_status=1 if b.get("is_error") is True else None,
                    ts=ts))
    return tuple(records)


def turn_evidence(transcript_path: Any) -> Tuple[ToolRecord, ...]:
    """``records_from_entries(read_turn_entries(transcript_path))``; ``()`` when the
    transcript cannot be read or its entries cannot be paired.

    An unpairable turn (a ``tool_use`` id that cannot be a dict key) is where this
    differs from validation-gate, which then judged the claim as a POSSIBLE one with
    no evidence. Here the claim keeps its own tier with no evidence: the same outcome,
    or a refusal where validation-gate would have asked its judge. Never weaker."""
    try:
        return records_from_entries(read_turn_entries(transcript_path))
    except Exception:
        return ()


def _omitted(n: int) -> str:
    return "\n[... %d characters omitted by the gate ...]\n" % n


def _entry_excerpt(text: str, budget: int = ENTRY_BUDGET, tail: int = ENTRY_TAIL) -> str:
    if len(text) <= budget:
        return text
    return text[: budget - tail] + _omitted(len(text) - budget) + text[-tail:]


def transcript_tail(transcript_path: Any, max_chars: int = TAIL_MAX_CHARS) -> str:
    """The judge's transcript excerpt: the last ``TAIL_ENTRIES`` lines of the
    transcript, each parsed and re-serialised, cut to its head and tail, then the last
    ``max_chars`` characters of them joined. ``""`` when the file cannot be read.

    Only the last ``EVIDENCE_TAIL_BYTES`` of a regular file are read (validation-gate
    read the whole file): the excerpt differs only when the last ``TAIL_ENTRIES`` lines
    do not fit in that window."""
    try:
        out = []
        for line in _tail_lines(transcript_path)[-TAIL_ENTRIES:]:
            try:
                out.append(_entry_excerpt(json.dumps(json.loads(line))))
            except Exception:
                continue
        return "\n".join(out)[-max_chars:]
    except Exception:
        return ""


STOP_FEEDBACK_PREFIX = "Stop hook feedback:"


def _feedback_text(entry: Any) -> str:
    return "\n".join(b.get("text", "") for b in _entry_blocks(entry)
                     if b.get("type") == "text" and isinstance(b.get("text"), str))


def refused_earlier_in_chain(transcript_path: Any, signatures: Tuple[str, ...]) -> bool:
    """Whether a stop that Claude Code re-runs after a Stop hook blocked
    (``stop_hook_active``) should pass, so a policy refuses at most once per chain.

    True when the transcript cannot be read (no way to tell whose block it was, so
    assume ours), or when, walking back from the end to the last message the user
    typed, an injected "Stop hook feedback:" entry contains one of ``signatures``.
    A sibling hook's feedback does not count: its block says nothing about ours.
    Tool-result carriers are skipped; anything else ends the walk. This is the
    "blocks once" rule of validation-gate's ``stop_chain.own_block_in_chain``.
    """
    lines = _tail_lines(transcript_path)
    entries = []
    for line in lines:
        try:
            entries.append(json.loads(line))
        except (ValueError, RecursionError):
            continue
    if not entries:
        return True
    for entry in reversed(entries):
        if not isinstance(entry, dict) or _entry_role(entry) != "user":
            continue
        blocks = _entry_blocks(entry)
        if any(b.get("type") == "tool_result" for b in blocks):
            continue
        text = _feedback_text(entry)
        if text.lstrip().startswith(STOP_FEEDBACK_PREFIX):
            if any(sig in text for sig in signatures):
                return True
            continue
        return False
    return False
