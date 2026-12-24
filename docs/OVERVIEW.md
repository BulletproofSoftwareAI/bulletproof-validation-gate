# Overview

`bulletproof-validation-gate` is a **Claude Code plugin** with two hooks — `Stop` for the
main session and `SubagentStop` for subagent reports — that adversarially verify
completion claims. When an AI coding assistant ends a turn with
language like *"Done"*, *"Fixed"*, *"All working"*, the gate intercepts that final
message and routes it to a **judge model whose only job is to disprove the claim**. If
the claim lacks user-observable evidence, the turn is **blocked** and the assistant is
forced to re-engage and produce proof.

The judge is selectable (`VALIDATION_GATE_JUDGE`): a local [Ollama](https://ollama.com)
model, your Claude subscription through the `claude` CLI, or, on explicit opt-in, the
Anthropic API or any OpenAI-compatible endpoint. The default, `auto`, uses Ollama when it
is running with the model, else a logged-in `claude` CLI, and never a metered API unless
you allow it. With `VALIDATION_GATE_JUDGE=ollama` the only network call is to the Ollama
endpoint. A cloud second opinion and a notifier exist but are **off** unless you enable them.

## Why it exists

AI assistants routinely declare success without showing evidence. "Done!" is cheap;
proof is not. The result is a stream of unverified completion claims that a human then
has to QA by hand. This gate moves that check to the moment the claim is made — before
the turn is allowed to finish — and it does so with an **adversarial** verifier that is
prompted to *find reasons the claim is unsupported*, not to rubber-stamp it.

## What it does, concretely

1. **Pre-filter (cheap, regex).** On every `Stop` event, the gate scans the assistant's
   final message for completion language: `done`, `fixed`, `resolved`, `complete[d]`,
   `all set`, `working`, `deployed`, `in place`, `should (resolve|work|fix)`,
   `this closes`, `up and running`, `good to go`, `ready to/for`, `verified`. If none
   match, the turn passes through silently (`{}`).

2. **Deterministic evidence check (main gate, always on).** A message that states the
   work is done must show a command with its output, a test result line, a URL with an
   HTTP status, or a file:line, all from a tool run in the same turn (a cited file:line
   counts only if the turn read that file; `echo` output never counts). If not, a
   plain statement that the work is done is refused with two sentences naming the missing
   evidence and what would satisfy it; looser completion wording goes to the judge, or is
   refused the same way when there is no judge. No model is needed,
   so this holds on a fresh machine with no judge; the log then says, in one line, that
   the deeper check is off and how to turn it on.

3. **Adversarial verification (judge model).** If completion language is present and
   the evidence check passed, the claim — plus a tail of the session transcript — is sent to the judge backend with a
   prompt that instructs it to **disprove** the claim. A claim **PASSES** only if it has
   all three of: a concrete subject, cited observable evidence (file paths, command
   output, URLs, timestamps, test results), and evidence that matches the claim — or it
   explicitly marks itself *pending verification*.

4. **Enforcement.** On `FAIL`, the hook returns
   `{"decision":"block","reason":"…"}`; Claude Code surfaces the refutation and the
   assistant must produce the missing evidence before finishing. On `PASS` the turn is
   allowed through. If the verifier cannot answer, the main gate blocks with a
   "could not verify" message (fail closed, configurable); the subagent gate passes
   (fail open, configurable).

5. **Subagents.** The `SubagentStop` gate applies a stricter bar to a subagent's final
   report — checkable citations (file:line, command + output, URL + status) — because
   an orchestrating agent relays it without re-checking.

6. **Audit.** Every invocation writes a 0600 verdict JSON file and appends a log line.

## The verdict contract

The verifier is asked to emit exactly one line of JSON:

```json
{"verdict": "PASS" | "FAIL", "reason": "<one sentence>", "missing_evidence": "<what was needed, or empty>"}
```

- **PASS** requires: (1) a specific, testable subject; (2) observable evidence cited;
  (3) the evidence matches the claim **or** the claim is explicitly marked
  "pending verification" / "untested" / "awaiting next cycle".
- **FAIL** on any of: a bare declaration with no evidence; evidence that does not match
  the claim; future work described as already complete; or "I wrote the code" offered as
  the proof.

## Design principles

- **An unverified claim is not a verified one.** If the verifier cannot answer, the
  main gate blocks once and says the problem is availability, not judgement; you can
  switch it to fail open. The subagent gate fails open by default so delegated work is
  never wedged.
- **Never wedge the session.** Each gate blocks at most once per turn chain, a 90 s
  budget with a hard backstop bounds every run, and a block by a sibling Stop gate does
  not exempt this one (`stop_chain.py`).
- **Zero third-party dependencies.** The entire tool imports only the Python standard
  library — no `pip install`, no virtualenv, nothing to drift. See [SBOM.md](SBOM.md).
- **Local first, never metered by surprise.** With Ollama running, the claim and
  transcript excerpt go only to the configured Ollama endpoint (localhost by default).
  Without it, `auto` uses your Claude subscription through the `claude` CLI; a metered
  API is used only when you select it or set `VALIDATION_GATE_ALLOW_METERED=1`. Cloud
  confirmation and notifications are opt-in, and tests prove what is contacted.
- **Backend-agnostic.** One prompt and one verdict parser for every backend: Ollama,
  `claude -p` (isolated: no user plugins, hooks, MCP servers or tools), the Anthropic
  Messages API, or any OpenAI-compatible `/chat/completions` endpoint (OpenAI, Gemini,
  OpenRouter, LM Studio, vLLM). See the README "Choosing a judge backend".

## What it is *not*

- It is **not** a linter, test runner, or CI gate — it judges the *claim*, not the code.
- It does **not** guarantee correctness; it raises the bar for what counts as "done" by
  demanding evidence, and it is only as strict as the verifier model you point it at.
- It is **not** a network service — it is a set of scripts Claude Code executes on the
  `Stop` and `SubagentStop` events.

## Repository layout

| Path | Purpose |
|------|---------|
| `completion_claim_gate.py` | The `Stop` hook: main-session completion claims |
| `subagent_completion_gate.py` | The `SubagentStop` hook: subagent reports |
| `intent_judge.py` | Log-only intent judge on `Stop`; does nothing unless `VALIDATION_GATE_INTENT=shadow` |
| `vendor/`, `tools/` | The bulletproof-core copy the `Stop` gate imports, and the script that refreshes it (added after 0.5.0) |
| `stop_chain.py` | Shared "whose block was it?" logic (canonical copy; vendored by sibling gates) |
| `.claude-plugin/plugin.json`, `hooks/hooks.json` | Plugin manifest (version source) and hook registration |
| `.claude-plugin/marketplace.json` | Single-plugin marketplace for `/plugin marketplace add` |
| `config.example.json` | Example config file (placeholders only) |
| `install.sh`, `settings.snippet.json` | Manual / managed-settings registration |
| `tests/` | Hermetic unittest suite and the `test_gate.sh` smoke test |
| `.github/workflows/` | CI (macOS unittest + smoke, Linux gate-alone check) and CodeQL |
| `docs/` | This documentation set and the SBOM |

## Where to go next

- [INSTALL.md](INSTALL.md) — install Ollama, pull a model, wire up the hook.
- [HOW-TO-USE.md](HOW-TO-USE.md) — what blocking looks like, how to respond, tuning strictness.
- [ADMINISTRATOR.md](ADMINISTRATOR.md) — configuration, verdict logging, verifier-down behaviour, operations.
- [SBOM.md](SBOM.md) — dependency posture (spoiler: none).

---

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).
