# Administrator guide

This guide covers operating `bulletproof-validation-gate`: configuration, verdict
logging, the optional notifier and cloud confirmer, behaviour when the verifier is down,
and hardened installs.

The gates are stdlib-only Python scripts that Claude Code runs on every `Stop` and
`SubagentStop` event. There is **no service, database or container**. The only moving
part is the judge backend, which you run or log in to separately: a local Ollama
endpoint, the `claude` CLI, or an API you opt in to (`VALIDATION_GATE_JUDGE`; see the
README "Choosing a judge backend"). Hardened installs that run hooks under `env -i`
should pin `VALIDATION_GATE_JUDGE` in `validation-gate.json` next to the gates: under
a bare `env -i` there is no `PATH` to find `claude` and no API key in the environment. With
`claude-cli`, launchers should forward `VALIDATION_GATE_IN_JUDGE` (the recursion guard
variable); when they do not, the judge directory's cwd marker still stops a gate running
inside the judge session from judging again (README "How recursion is prevented").
What a hardened launcher must pass for each backend (the `claude` CLI needs `USER`, which
the gate fills for the judge when it is missing):

| Backend | The launcher must pass | Notes |
|---|---|---|
| `ollama` | `HOME` | Put `OLLAMA_URL` / `OLLAMA_VERIFIER_MODEL` in `validation-gate.json`. |
| `claude-cli` | `HOME`, and a `PATH` that finds `claude` (or set `VALIDATION_GATE_CLAUDE_CLI_CMD` to its full path in `validation-gate.json`) | On macOS (where this was measured) the CLI finds its login only when `USER` is set (`env -i HOME=… PATH=… claude auth status --json` reports `"loggedIn": false`; adding `USER` makes it `true`; `LOGNAME` alone does not). The gate fills a missing `USER` / `LOGNAME` for the judge from the password database for its own uid and copies nothing else in. Forward `TMPDIR` if your sessions set a custom one, and `VALIDATION_GATE_IN_JUDGE` if you can (see "How recursion is prevented"). |
| `anthropic` / `openai-compatible` | `HOME`, and the key variable (`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`, or the names set in `VALIDATION_GATE_*_KEY_ENV`) | Keys are read only from the environment, never from the config file. |
| `auto` | the union of the backends it may reach | Pin a backend in `validation-gate.json` instead. |


## Configuration

The full table of settings, with defaults, is in the
[README "Configuration" section](../README.md#configuration) — it is the single
reference and a test (`tests/test_static_contract.py`, S-02) fails if a setting the code
reads is missing from it.

How settings are resolved, for every setting:

1. the environment variable of that name, if set (even to an empty string);
2. otherwise the key of that name in the config file;
3. otherwise the default.

The config file is the **first** of these that exists, and only that one is read:

1. `$VALIDATION_GATE_CONFIG` (an explicit path; if it does not exist, that is logged and
   defaults apply — the other locations are not tried);
2. `validation-gate.json` in the directory holding the gate scripts (an administrator's
   file; in a hardened install it is root-owned);
3. `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json` (the user's file).

The file must be a regular file holding one JSON object, at most 64 KiB, and **not
group- or world-writable** (anyone who can write it can switch the gate off). A file that
fails any check is ignored as a whole and one line naming the reason is written to the
gate log (`config file <path> ignored: <reason>`). Values may be strings, numbers or
booleans (`true` → `"1"`, `false` → `"0"`).

**Locked settings.** `validation-gate.json` next to the gates (and only that file) may
list setting names under `"locked"`, for example
`"locked": ["COMPLETION_GATE_FAIL_CLOSED", "VALIDATION_GATE_JUDGE", "VALIDATION_GATE_NOTIFY"]`.
For a locked setting the order above does not apply: it takes the admin file's value, or
its default when the file gives none, and the environment (a `settings.json` `env` block
included) and any other config file are ignored for it. The admin file is read for its
locks even when `VALIDATION_GATE_CONFIG` names another file. Locking
`COMPLETION_GATE_FAIL_CLOSED` also locks `VALIDATION_GATE_STRICT`. Each overridden value
is logged (`admin-locked setting <name>: environment value ignored`). Locks bind only when
the user cannot write the file or its directory: keep both root-owned.

**A refused admin file.** If `validation-gate.json` next to the gates exists but fails a
check, nothing in it applies, locks included. The main gate then shows the user a
`systemMessage` naming the file and the reason on every `Stop` it judges, and `auto`
judges with local Ollama only (no `claude` CLI, no API) in both gates until the file is
fixed or removed.

Three settings are environment-only: `VALIDATION_GATE_CONFIG`, `CLAUDE_CONFIG_DIR`, and
`COMPLETION_GATE_SKIP_HEADLESS` (a per-process switch for unattended runs; never a file
key, so it cannot disable the gate globally by accident).

Fixed in code on purpose: the 90 s hook budget and its margins, the judge-lock waits,
and every condition of the machine-JSON skip.

### Where the request goes

With the Ollama backend the verifier is one POST to `OLLAMA_URL` (http or https only).
The other backends run `claude -p` (README "`claude-cli` isolation") or POST to the
configured API URL, with the same prompt:

```json
{
  "model": "<OLLAMA_VERIFIER_MODEL>",
  "prompt": "<adversarial prompt; the claim and transcript tail inside per-call random fences>",
  "stream": false,
  "think": false,
  "keep_alive": "<OLLAMA_VERIFIER_KEEP_ALIVE>",
  "options": {"temperature": 0.1, "num_ctx": 8192}
}
```

`think: false` suppresses reasoning preambles; a `<think>` strip and a code-fence strip
are applied defensively before parsing. Calls from both gates are serialised through a
lock file at `${CLAUDE_CONFIG_DIR:-~/.claude}/state/judge-lock/ollama-judge.lock`
(owner-only, verified before use); a wait that runs out proceeds unserialised rather
than failing.

## What leaves the machine

See the README table [What leaves your machine](../README.md#what-leaves-your-machine).
With default settings and an Ollama that answers with the model, the only connection is
to `OLLAMA_URL` (`tests/test_privacy_defaults.py` proves it with process-spawn and socket
recorders). When Ollama is not usable, the default `auto` judge runs `claude auth status`
and then `claude -p`, which sends the claim and transcript excerpt to Anthropic through
your Claude login. Pin `VALIDATION_GATE_JUDGE=ollama` to make "only `OLLAMA_URL`"
unconditional.

### Optional: cloud second opinion (`GEMINI_VERIFIER_CONFIRM=1`)

When enabled, a **local FAIL** is not final: the gate runs
`<GEMINI_VERIFIER_CMD> -p <prompt>` (default command `agy`) with the same prompt plus a
"do not use tools" preamble. Its PASS overturns the block (logged as `OVERRIDE`); its
FAIL or any error keeps the block. `GEMINI_API_KEY` and `GOOGLE_API_KEY` are removed
from the child environment, so the CLI can only use its own login — never a metered key. The claim
excerpt and transcript tail are sent to that CLI's provider: enable this only if that is
acceptable for your sessions.

### Optional: notifier (`VALIDATION_GATE_NOTIFY`)

An executable run as:

```
<VALIDATION_GATE_NOTIFY> error "<subject>" "<body>"
```

- on a FAIL (`Completion claim gate: FAIL` / `Subagent completion gate: FAIL`), body:
  reason, session id, verdict file path;
- on a main-gate verifier outage (`Completion claim gate: VERIFIER DOWN`), body: the
  error and what the gate did — `BLOCKED` when failing closed, `let the turn through`
  when `COMPLETION_GATE_FAIL_CLOSED=0`.

It runs with an argv list (no shell), a 5 s cap clamped to the remaining hook budget,
and output discarded. Failures are ignored. It is privileged configuration: whoever can
set it can make the hook run a program of their choosing.

## Verdict logging and audit

| What | Default location |
|------|------------------|
| Main-gate verdicts | `<state dir>/completion/<UTC-timestamp>_<session-id-prefix>.json` |
| Subagent verdicts | `<state dir>/subagent/<UTC-timestamp>_<agent_type>_<agent-id-prefix>.json` |
| Logs | `<state dir>/completion_gate.log`, `<state dir>/subagent_gate.log` |

`<state dir>` is `VALIDATION_GATE_STATE_DIR`, default
`${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate`. Directories are created 0700 and
files 0600: verdicts embed the first 2000 characters of the judged message, which can
contain anything that passed through the session.

A main-gate verdict file:

```json
{
  "timestamp": "20261029T191500Z",
  "session_id": "<full session id>",
  "claim_excerpt": "<first 2000 chars of the final message>",
  "verdict": {
    "verdict": "PASS | FAIL | ERROR",
    "reason": "<one sentence>",
    "missing_evidence": "<what was needed, or empty>",
    "latency_ms": 1234,
    "timeout_s": 60.0,
    "lock": "acquired",
    "lock_wait_ms": 0
  },
  "confirmer": { "...": "present only when the cloud confirmer ran" }
}
```

A machine-JSON skip writes the same file with `"verdict": {"verdict":
"SKIP_NONINTERACTIVE_JSON"}` and a `skip` block (message SHA-256, length, top-level
keys) instead of a judgement — the skip is never silent.

> **Retention.** Nothing prunes verdicts or logs. Rotate on your own schedule, e.g.
> `find ~/.claude/validation-gate -name '*.json' -mtime +30 -delete`.

## When the verifier is down

| Gate | Default | Switch |
|------|---------|--------|
| Main (`Stop`) | **fail closed**: the claim is blocked with "could not verify … this is a verifier availability problem" | `COMPLETION_GATE_FAIL_CLOSED=0` lets it through (logged, notified if configured) |
| Main (`Stop`), **no judge at all** under `auto` | **deterministic-only**: the evidence check decides (a done-claim with no command output, test result, URL with a status or file:line in the turn is refused, naming what is missing); one `deeper check off` log line per `Stop` says how to turn the judge on | Start Ollama, or `claude auth login`; pin `VALIDATION_GATE_JUDGE` to a backend to treat its absence as an outage instead |
| Subagent (`SubagentStop`) | **fail open**: the report passes | `SUBAGENT_GATE_FAIL_CLOSED=1` blocks |

"Down" means: connection refused, DNS failure, timeout (clamped to the hook budget), an
HTTP error, a non-http(s) `OLLAMA_URL`, or a reply that is not the expected JSON. A
well-formed JSON reply whose verdict is missing or is neither PASS nor FAIL is a verifier
ERROR too (since 0.3.1; before that it passed).

Loop safety: each gate blocks at most once per turn chain. On a `stop_hook_active`
continuation the main gate reads the transcript and passes only if **its own** block
(a FAIL refusal, a "could not verify" block, or a pre-registered-gate refusal; the
"could not verify" block was added in 0.3.1) caused the continuation (`stop_chain.py`), so a sibling Stop gate's block does not
exempt it.

Hook budget: the main gate budgets 90 s (`HOOK_BUDGET_S`) minus a 10 s margin, clamps
every step (lock wait, Ollama, confirmer, notifier) to what is left, and arms a SIGALRM
backstop 3 s before the deadline that emits the fail-closed block if anything still
hangs. The subagent gate has a 300 s watchdog. Register the hooks with timeouts of at
least 90 s and 300 s (the shipped values are 90 and 330: each gate's own bound plus a
margin, so Claude Code never kills a gate before it answers).

Parallel subagents share one judge lock with the main gate, and each subagent gate waits
up to 60 s for it. When several subagents finish together their reports are judged one at
a time, so a fan-out of five can add a minute or more before the parent turn continues.

## Tuning

- **Fewer false blocks:** use a larger verifier model; the 3B default errs toward FAIL.
- **Latency:** keep the model warm (`OLLAMA_VERIFIER_KEEP_ALIVE`, default `24h`); raise
  `OLLAMA_NUM_PARALLEL` on the Ollama server if other workloads share it.
- **Unattended runs:** set `COMPLETION_GATE_SKIP_HEADLESS=1` in the environment of runs
  that have no reader for a block. Pure machine-JSON output of a genuine `claude -p`
  session on macOS is skipped automatically, with an audit record.

## Operational checklist

- [ ] Ollama running and the model pulled (`ollama list`).
- [ ] Both hooks registered; `Stop` timeout ≥ 90 (seconds), `SubagentStop` ≥ 300.
- [ ] Config file, if any, not group/world-writable; no `ignored:` line in the gate log.
- [ ] `bash tests/test_gate.sh` ends with `smoke_hooks: 9/9 passed`.
- [ ] (Optional) notifier / confirmer enabled deliberately, not by accident.

## Security notes

- The judged text is **untrusted** (it can contain anything the assistant copied). It is
  fenced with per-call random markers and declared as data; a crafted message can still
  try to steer the verdict, so do not extend the gate to act on verifier output.
- `OLLAMA_URL`, `VALIDATION_GATE_NOTIFY` and `GEMINI_VERIFIER_CMD` decide where data
  goes and what runs: treat the config file and environment that set them like your
  `settings.json`.
- See [SECURITY.md](../SECURITY.md) for reporting.

---

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).
