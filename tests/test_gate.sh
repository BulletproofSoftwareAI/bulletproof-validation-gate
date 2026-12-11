#!/usr/bin/env bash
# Smoke test: both hook scripts run as Claude Code runs them, against a FAKE verifier
# (no Ollama needed, nothing leaves the machine). Cases: pass-through, block on a claim
# with no evidence, block on FAIL, pass on PASS, fail-closed main gate when a pinned
# verifier is down, deterministic-only main gate with no judge at all, fail-open subagent
# gate, hostile payload, and 0700 verdict storage. See tests/smoke_hooks.py.
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$DIR/smoke_hooks.py"
