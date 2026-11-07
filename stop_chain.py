#!/usr/bin/env python3
"""Shared turn-chain reasoning for Stop hooks.

CANONICAL SOURCE: this file is owned by bulletproof-validation-gate. Other
products that run sibling Stop gates (e.g. bulletproof-governance-plugin) vendor
a pinned copy; change it here first, then re-vendor. tests/test_static_contract.py
pins its SHA-256 so an edit is always a deliberate, announced change.

THE DEFECT THIS EXISTS TO CLOSE. `stop_hook_active` in a Stop hook's stdin
payload is a BARE BOOLEAN. It means "some Stop hook blocked earlier in this
chain" — not "I blocked". Every gate that returned early on it was exempt
whenever a SIBLING fired, so blocks that sibling gates exist to make were
silently skipped on continuation turns. Gates that suppress each other are
worse than one gate.

WHAT MAKES THE FIX POSSIBLE. Claude Code injects a blocked hook's reason back
into the transcript as a real `user` entry: role "user", `isMeta` true, content a
BARE STRING whose first line is exactly "Stop hook feedback:" (observed shape).
So a gate does not have to guess whose block it was — it can read it.

HOW TO USE IT. Replace

    if data.get("stop_hook_active"):
        return emit_pass()

with

    if data.get("stop_hook_active") and own_block_in_chain(entries, MY_SIGS):
        return emit_pass()

where MY_SIGS are substrings unique to that gate's own block reason. The
one-block-per-chain budget is preserved exactly; it is simply no longer
spendable by a different gate.

WHY THE OWN-SIGNATURE CHECK IS LOAD-BEARING, NOT JUST LOOP HYGIENE. Some gates
are idempotent under blocking — tell the model it asked an open-ended question
and the next turn asks differently, so the condition clears. Others are not: a
gate that requires a document to be copied somewhere re-fires on every turn
until it is. For those, skipping on your own signature is the only thing
standing between "block once" and "block forever".
"""

from __future__ import annotations

STOP_FEEDBACK_PREFIX = "Stop hook feedback:"


def _role_of(entry) -> str:
    msg = entry.get("message")
    if isinstance(msg, dict) and msg.get("role"):
        return msg["role"]
    return entry.get("type") or ""


def _content_of(entry):
    msg = entry.get("message")
    if isinstance(msg, dict):
        c = msg.get("content")
        if isinstance(c, list):
            return c
        if isinstance(c, str):
            return [{"type": "text", "text": c}]
    return []


def _text_of(entry) -> str:
    return "\n".join(
        b.get("text", "")
        for b in _content_of(entry)
        if isinstance(b, dict) and b.get("type") == "text"
    )


def is_stop_feedback(entry) -> bool:
    """A blocked Stop hook's reason, injected back by the harness."""
    if not isinstance(entry, dict) or _role_of(entry) != "user":
        return False
    return _text_of(entry).lstrip().startswith(STOP_FEEDBACK_PREFIX)


def own_block_in_chain(entries, signatures) -> bool:
    """Did a gate whose reason contains any of `signatures` block in this chain?

    Walks back to the last genuine user message — the chain start — reading each
    injected Stop-hook reason on the way. Tool_result carriers are not
    boundaries. A message that is neither feedback nor a tool_result ends the
    walk: it is the user's own turn, and nothing before it belongs to this chain.

    Erring toward True costs a missed nag; erring toward False risks a second
    block. So anything unclassifiable ends the walk rather than being treated as
    more chain.
    """
    if not signatures:
        return False
    for entry in reversed(entries):
        if not isinstance(entry, dict) or _role_of(entry) != "user":
            continue
        blocks = _content_of(entry)
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in blocks):
            continue
        text = _text_of(entry)
        if text.lstrip().startswith(STOP_FEEDBACK_PREFIX):
            if any(sig in text for sig in signatures):
                return True
            continue  # a sibling's block says nothing about ours
        return False  # genuine user message: chain start
    return False
