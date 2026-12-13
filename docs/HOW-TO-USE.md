# How to use

Once the hooks are installed (see [INSTALL.md](INSTALL.md)) and a judge backend is
available (Ollama running, or the `claude` CLI logged in; see the README "Choosing a judge
backend"), the gates work automatically. You do not invoke them directly — Claude Code fires the main
gate on the `Stop` event and the subagent gate on `SubagentStop`, and honours their
block/pass response.

## The lifecycle of a turn

1. The assistant finishes a turn. Claude Code sends the `Stop` payload to the gate on
   stdin.
2. The gate reads `last_assistant_message`. If it contains **no completion language**,
   the gate returns `{}` and the turn ends normally — you see nothing.
3. If it **does** contain completion language and states the work is done, the gate
   first checks the turn for evidence: a command with its output, a test result line, a
   URL with an HTTP status, or a file:line, all from a tool run in the turn (a file:line
   the message cites counts only if the turn read that file; `echo` output never counts).
   With none, a plain statement that the work is done ("Done.", "I fixed it") is refused
   at once, and the refusal says in two sentences which evidence is missing and what would
   satisfy it. Looser completion wording goes to the judge instead, or is refused the same
   way when there is no judge. This check needs no model and runs even with no judge
   installed.
   Otherwise the gate sends the claim plus a transcript
   tail to the judge (`VALIDATION_GATE_JUDGE`; the local Ollama verifier when it is
   available) and waits for a verdict.
4. **PASS** → the turn is allowed through.
5. **FAIL** → the gate returns `{"decision":"block","reason":"…"}`. Claude Code surfaces
   the refutation and the assistant is forced to continue and produce evidence.
6. **No judge at all** (`auto` found no Ollama and no logged-in `claude` CLI) → the
   evidence check above decides alone, and the log has one `deeper check off` line
   saying how to turn the judge on.
7. **Verifier down** (unreachable, timed out, unparseable reply, or a verdict other than
   PASS/FAIL) → the main gate blocks
   with a "could not verify" message by default (fail closed); the subagent gate lets
   the report through by default. Both are configurable — see
   [ADMINISTRATOR.md](ADMINISTRATOR.md#when-the-verifier-is-down).

## Subagent reports

The `SubagentStop` gate holds a subagent's final report to a stricter bar, because an
orchestrating agent will relay it without re-checking: an uncaveated success claim must
carry a **checkable citation** — a file path with a line number or quoted snippet, a
command and its actual output, a URL and its status code, or a concrete identifier (PID,
container, commit SHA, timestamp). Honest limits ("written but not executed", "could not
verify X") always pass.

## What a block looks like

When a claim fails, the assistant receives a message like:

```
COMPLETION-CLAIM GATE refused this turn's done-claim.
Verifier (llama3.2:3b) verdict: FAIL
Reason: <one-sentence refutation from the verifier>
Missing evidence: <what was needed but not shown>

Action: either produce the missing user-observable evidence (file path inspected,
command output shown, URL curled, timestamp observed) in your next message, or
explicitly downgrade the claim to 'deployed pending verification' with the test that
must pass before it can be considered done.
```

The assistant then re-engages: it inspects a file and shows the contents, runs a command
and pastes the output, curls a URL, or explicitly downgrades the claim.

## How to make a claim that PASSES

A claim passes only if it satisfies all three of the verifier's PASS conditions:

1. **A specific, testable subject** — *what* was done, concrete enough to check. Not
   "everything works" but "the `/health` endpoint returns 200".
2. **Cited observable evidence** — a file path you inspected and its contents, a command
   and its output, a URL you curled and the status, a timestamp, a verdict file, a test
   result. Describing what you *did* is not evidence; showing the *result* is.
3. **Evidence that matches the claim** — the output actually demonstrates the claimed
   outcome. (Or the claim explicitly marks itself *pending verification* /
   *untested* / *awaiting next cycle*.)

**Fails** on any of: a bare declaration (`done`, `fixed`, `in place`) with no evidence;
evidence that does not match the claim; future work described as already complete; or
"I wrote the code" offered as the proof.

### Examples

**Fails** — bare declaration, no evidence:

> Done. The login bug is fixed and everything is working now.

**Passes** — subject + matching, observable evidence:

> Fixed the login redirect. `curl -sI localhost:3000/login` now returns
> `HTTP/1.1 200` (was 500). The failing test `test_login_redirect` passes:
> `pytest -q tests/test_login.py` → `1 passed in 0.42s`.

**Passes** — explicitly downgraded when evidence isn't available yet:

> Deployed the config change, pending verification. I could not reach the staging host
> from here; the test that must pass before this is "done" is
> `curl -sf https://staging/health` returning 200.

## Completion language that triggers the gate

The gate pre-filters on these patterns (case-insensitive, word-boundary): `done`,
`fixed`, `resolved`, `complete`/`completed`, `all set`, `working`, `deployed`,
`in place`, `should resolve`/`should work`/`should fix`, `this closes`,
`up and running`, `good to go`, `ready to`/`ready for`, `verified`.

If your final message contains none of these, the verifier is never called (fast path).

## Tuning strictness

- **Too strict?** Small models (3B) tend to err toward blocking. Point the gates at a
  larger, more capable model, in `~/.claude/validation-gate/config.json`:
  ```json
  { "OLLAMA_VERIFIER_MODEL": "gemma4:26b" }
  ```
- **Too slow?** A smaller model or a warmer cache helps. The gate sets `keep_alive`
  (default `24h`) so the model stays resident between calls. Every call is clamped to
  the gate's 90-second budget, so raising `OLLAMA_VERIFIER_TIMEOUT_S` beyond that has no
  effect.
- **Verifier down.** The main gate fails **closed** by default: a claim it cannot verify
  is blocked once, with a message saying the verifier is unavailable. Set
  `COMPLETION_GATE_FAIL_CLOSED=0` to let such claims through instead.
- **Loop protection.** Each gate blocks at most once per turn chain: a continuation
  caused by its own block is let through. A block by a *different* Stop gate does not
  exempt it.

## Inspecting verdicts

Every verifier invocation writes a verdict file (0600) and a log line. To review recent
verdicts:

```bash
ls -t ~/.claude/validation-gate/completion | head
cat ~/.claude/validation-gate/completion/<latest>.json
tail ~/.claude/validation-gate/completion_gate.log
tail ~/.claude/validation-gate/subagent_gate.log
```

See [ADMINISTRATOR.md](ADMINISTRATOR.md#verdict-logging-and-audit) for the verdict file
format and log semantics.

## Testing the gate manually

You can feed the gate a synthetic `Stop` payload to see its behavior without waiting for
a real turn:

```bash
# Pass-through (no completion language):
echo '{"last_assistant_message":"Here is the plan."}' | python3 completion_claim_gate.py

# Block (bare claim; with Ollama down this is the "could not verify" block):
echo '{"last_assistant_message":"Done. Everything is fixed and working."}' \
  | python3 completion_claim_gate.py
```

Or run the bundled smoke test against a fake verifier: `bash tests/test_gate.sh`.

---

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).
