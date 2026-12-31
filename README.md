# bulletproof-validation-gate

**A Claude Code Stop hook that refuses unverified "done" claims — an adversarial verifier for completion.**

![bulletproof-validation-gate — overview](docs/media/infographic.png)

> Docs: [OVERVIEW](docs/OVERVIEW.md) · [INSTALL](docs/INSTALL.md) · [HOW-TO-USE](docs/HOW-TO-USE.md) · [ADMINISTRATOR](docs/ADMINISTRATOR.md) · [SBOM](docs/SBOM.md) · [CHANGELOG](CHANGELOG.md) · [scan report](docs/scan/scan-report.md) (covers 0.1.x). The infographic is in [`docs/media/`](docs/media/); the slide deck, explainer video and briefing are in [`media/`](media/). They describe 0.5.0, except the video, which describes 0.3.12.

AI coding assistants love to say "Done!", "Fixed!", "All working!" — often without
actually showing you the evidence. `bulletproof-validation-gate` is a Claude Code
plugin with two hooks that intercept those claims and route them to a judge model (a
local Ollama model when one is running; see the judge backend below) whose
only job is to **disprove** them. If the claim lacks user-observable evidence, the turn
is **blocked** and the assistant is forced to re-engage and produce proof.

- **`Stop`** — `completion_claim_gate.py` judges the main session's final message.
- **`SubagentStop`** — `subagent_completion_gate.py` judges a subagent's report before
  the orchestrating agent can relay it, with a stricter bar (checkable citations).

**Judge backend (0.3.0):** the verifier is whichever backend you pick with
`VALIDATION_GATE_JUDGE`: a local [Ollama](https://ollama.com) model, your Claude
subscription through the `claude` CLI, the Anthropic API, or any OpenAI-compatible
endpoint (OpenAI, Gemini, OpenRouter, LM Studio, vLLM). The default, `auto`, uses Ollama
when it is running with the model pulled, else your logged-in `claude` CLI, and **never
picks a metered API on its own**. See [Choosing a judge backend](#choosing-a-judge-backend).

**Privacy:** with `VALIDATION_GATE_JUDGE=ollama` the only network call either hook makes is
to the Ollama endpoint (`http://localhost:11434`). Under `auto`, when Ollama is not
usable, claims go to Anthropic through your `claude` login instead. Pin `ollama` to stay
local-only. The optional cloud second opinion and the optional notifier are both **off**
unless you turn them on. See [What leaves your machine](#what-leaves-your-machine).

## How it works

1. On every turn end (`Stop`) and every subagent finish (`SubagentStop`), the hook scans
   the final message for completion language (`done`, `fixed`, `resolved`, `deployed`,
   `working`, `verified`, …). No match: it returns `{}` at once.
2. **Deterministic evidence check (main gate, always on, no model needed).** A message
   that states the work is done must come with observable evidence in the same turn: a
   command run together with its output, a test result line, a URL with an HTTP status,
   or a file:line. All of it must come from a tool run in the turn (typed into the final
   message it costs nothing to invent): a file:line counts when it is in tool output, or
   when the message cites it and the turn read that file. A command that only echoes text
   (`echo`, `printf`) proves nothing.
   "The tests pass" needs a test result line; "deployed" or "live" needs a URL with a
   status or a command with its output. Without it the turn is refused in two plain
   sentences that say what is missing and what would satisfy it, for example:
   `This turn says the tests pass but shows no test result line in any tool output. To
   satisfy this, run the tests in this turn so their summary line (for example "12 passed
   in 0.31s") is in the output.` The newest test run decides: one that shows failures,
   or ran no tests, does not prove the tests pass. Claims come in two tiers. A plain statement that the work is done ("Done.",
   "Task complete.", "I fixed the parser", "everything is deployed", "all tests pass") is
   refused without evidence whatever a judge says. Completion wording that may not be a
   claim about this turn ("Phase 1 was completed by the previous team", "glad it's working
   now") goes to the judge as before, and is refused without evidence only when there is
   no judge to read it. Negated, hedged, future, conditional and question forms ("not
   done yet", "it might be fixed", "once it is deployed", "is it done?"), code, and a
   word that merely appears ("a fixed-size queue") are not claims. For a plain statement the judge below runs only after this
   check passes, so it can add a refusal but never remove one; looser wording without
   evidence is left to the judge to read. With no judge installed or logged in, this
   check is the whole gate, and the log says so in one `deeper check off: ...` line.
3. If the check passes (the subagent gate has no such check and starts here), it sends the claim and a tail of the transcript to the judge backend
   with an **adversarial** prompt: *find evidence this claim is unsupported — do NOT
   confirm, disprove.* The judged text is fenced with per-call random markers and
   declared as data, so it cannot forge the fences or pose as instructions.
4. A claim **PASSES** only if it has a concrete subject, cites observable evidence
   (file paths, command output, URLs, timestamps, test results) that matches the claim —
   or it explicitly marks itself "pending verification".
5. On **FAIL** the hook returns `{"decision":"block","reason":"…"}`, which Claude Code
   surfaces so the assistant must produce the missing evidence before finishing.
6. Every verdict is written (0600) to a private verdict directory and a log line.

Safety rails: one block per turn chain (a gate never re-blocks its own continuation, and
a sibling Stop gate's block no longer exempts it — see `stop_chain.py`), a 90-second hook
budget with a hard backstop, a shared lock that serialises judge calls, and an audited
skip for pure machine-JSON output of genuine `claude -p` runs (macOS only).

## Install

### As a Claude Code plugin (recommended)

1. Give the gate a judge (see [Choosing a judge backend](#choosing-a-judge-backend)).
   Either install [Ollama](https://ollama.com) and pull a verifier model (see
   [Choosing a verifier model](#choosing-a-verifier-model)):
   ```bash
   ollama pull llama3.2:3b      # the default: small and fast
   ollama pull gemma4:26b       # recommended for real protection (about 17 GB)
   ```
   or, with no Ollama, be logged in to Claude Code with a Claude subscription
   (`claude auth login`): the default `auto` backend then judges with `claude -p`
   and a small model (`haiku`).
2. Add the Bulletproof plugin catalog and install the plugin (this installs the gate only):
   ```
   /plugin marketplace add BulletproofSoftwareAI/bulletproof-marketplace
   /plugin install validation-gate@bulletproof
   ```
   `validation-gate@bulletproof` is the plugin's one install name, alone or with the rest of
   the suite. This repository is also a single-plugin marketplace for development; added as
   one it installs as `validation-gate@bulletproof-validation-gate`, so use one id or the other.
   Ports and install names of every Bulletproof product: [PORTS.md](https://github.com/BulletproofSoftwareAI/bulletproof-marketplace/blob/main/PORTS.md).
3. To use the recommended model, put this in `~/.claude/validation-gate/config.json`
   (file mode 0600 or 0644):
   ```json
   { "OLLAMA_VERIFIER_MODEL": "gemma4:26b" }
   ```

Updates arrive through `/plugin update` (or the marketplace auto-update) whenever a new
version is released; [CHANGELOG.md](CHANGELOG.md) lists what changed and any config
migration.

### Manually, or under managed settings

Clone the repo and register both hooks yourself — for setups that pin hooks in
`managed-settings.json` or run them under a hardened launcher. `./install.sh` prints the
snippet with absolute paths filled in; [`settings.snippet.json`](settings.snippet.json)
has the same structure. Details, including the hardened (root-owned) layout, are in
[docs/INSTALL.md](docs/INSTALL.md).

Hook `timeout` values are in **seconds**
([hooks reference](https://code.claude.com/docs/en/hooks), "Common fields": *"Seconds
before canceling"*). The gate's internal budget is 90 s, so its `Stop` entry must say
`"timeout": 90` or more. The 0.1.x snippet's `35000` meant almost ten hours.

## What leaves your machine

| Data | Default | When it leaves |
|------|---------|----------------|
| Claim + transcript tail → `OLLAMA_URL` | `http://localhost:11434/api/generate` | Only if you point `OLLAMA_URL` at a remote host. |
| Claim + transcript tail → Anthropic, through your `claude` login | **auto fallback** | Under `VALIDATION_GATE_JUDGE=auto` when Ollama is not running or lacks the model and `claude` is logged in with a Claude subscription (never while an administrator's config file is refused: see [Configuration](#configuration)); always with `VALIDATION_GATE_JUDGE=claude-cli`. Pin `VALIDATION_GATE_JUDGE=ollama` to prevent it. |
| Claim + transcript tail → Anthropic API / an OpenAI-compatible endpoint | **off** | Only with `VALIDATION_GATE_JUDGE=anthropic` / `openai-compatible`, or under `auto` with `VALIDATION_GATE_ALLOW_METERED=1` and the key variable set. Metered: billed per judged claim. |
| Claim + transcript tail → cloud CLI (`GEMINI_VERIFIER_CMD`, default `agy`) | **off** | Only with `GEMINI_VERIFIER_CONFIRM=1`, and only for claims the local verifier FAILed. |
| Subject/body (reason, session id, verdict path) → your notifier | **off** | Only with `VALIDATION_GATE_NOTIFY` set to an executable. |
| Telemetry / pre-registered gates (`_vendor/harness/`) | **absent** | Only if an administrator installs those modules next to the gate. |

`tests/test_privacy_defaults.py` proves the defaults: with a working fake `agy` on
`PATH`, a notifier sitting next to the gate and Ollama answering with the model, a FAIL
and a verifier outage start no process at all, and the only socket connection is to the
configured Ollama. `tests/test_judge_backends.py` proves that `auto` never uses a metered
API without the opt-in, and that no API key reaches stdout, stderr, the log or a verdict file.

## Configuration

Every setting is an environment variable **or** the same name as a key in a JSON config
file. The environment wins over the file; the file wins over the default. A config file
matters because hardened installs run hooks under `env -i`, where no environment
variable reaches the hook.

The config file is the **first** of these that exists (only that one is read):
1. the path in `VALIDATION_GATE_CONFIG`;
2. `validation-gate.json` next to the gate scripts (an administrator's file);
3. `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json` (yours).

If `VALIDATION_GATE_CONFIG` is set but names a missing file, defaults apply and the other
two files are not tried; an open error other than "not found" on file 2 also ends the
search (the reason is logged).

**Locked settings.** The administrator's file (2) may list setting names under
`"locked"`:

```json
{
  "COMPLETION_GATE_FAIL_CLOSED": "1",
  "VALIDATION_GATE_JUDGE": "ollama",
  "locked": ["COMPLETION_GATE_FAIL_CLOSED", "VALIDATION_GATE_JUDGE", "VALIDATION_GATE_MAIN",
             "VALIDATION_GATE_NOTIFY", "GEMINI_VERIFIER_CONFIRM", "GEMINI_VERIFIER_CMD"]
}
```

A locked setting takes the admin file's value, or its default when the file gives none,
whatever the environment (a `settings.json` `env` block included) or another config file
says. Locking `COMPLETION_GATE_FAIL_CLOSED` also locks its 0.1.x name
`VALIDATION_GATE_STRICT`. The admin file is read for its locks even when
`VALIDATION_GATE_CONFIG` names another file, and each value a lock overrides is logged
(`admin-locked setting <name>: environment value ignored`, or `config file value
ignored`). A `"locked"` list in any other file is ignored, and so is one in an admin
file that is refused (see below). The environment-only switches
(`COMPLETION_GATE_SKIP_HEADLESS`, `VALIDATION_GATE_IN_JUDGE`) cannot be locked. Locks
bind only where the user cannot write the admin file or the directory holding it (a
root-owned hardened install); in a plain plugin install the user owns both.

A config file must be a regular file holding a JSON object, at most 64 KiB, and not
group- or world-writable; anything else is ignored and the reason is logged. Values may
be strings, numbers or booleans.
Timeouts are whole seconds from 1 to 3600: a fraction is dropped (`60.5` → 60), a value
below 1 becomes 1, a value above 3600 becomes 3600, and a value that is not a number (or is
NaN or infinite) falls back to the default.
See [`config.example.json`](config.example.json).

**A refused administrator's file does not change the judge.** When `validation-gate.json`
next to the gates exists but is refused (group- or world-writable, a symlink, not a
regular file, too large, or not a JSON object), none of its settings or locks apply.
Then, on every `Stop` the main gate judges, the hook output carries a `systemMessage`
(shown to the user) naming the file and the reason, and `auto` judges with local Ollama
only: it does not fall back to the `claude` CLI or to an API, in either gate, so a broken
admin file cannot send claims off the machine. Without a usable Ollama that is the usual
verifier ERROR (blocked while `COMPLETION_GATE_FAIL_CLOSED=1`). A backend named in
`VALIDATION_GATE_JUDGE` is used as named.

### Judge backend (both gates)

| Setting | Default | Purpose |
|---------|---------|---------|
| `VALIDATION_GATE_JUDGE` | `auto` | `auto`, `ollama`, `claude-cli`, `anthropic` or `openai-compatible`. See [Choosing a judge backend](#choosing-a-judge-backend). |
| `VALIDATION_GATE_ALLOW_METERED` | `0` | `1` lets `auto` choose a metered API (`anthropic`, then `openai-compatible`) when its key variable is set, and a `claude` CLI logged in without a Claude subscription. Explicitly selected backends do not need it. |
| `VALIDATION_GATE_CLAUDE_CLI_CMD` | `claude` | The Claude Code CLI (name on `PATH` or a full path). |
| `VALIDATION_GATE_CLAUDE_CLI_MODEL` | `haiku` | `--model` for the `claude -p` judge. |
| `VALIDATION_GATE_CLAUDE_CLI_TIMEOUT_S` | `60` | Seconds per judge run (clamped to the 90 s hook budget in the main gate). |
| `VALIDATION_GATE_ANTHROPIC_URL` | `https://api.anthropic.com/v1/messages` | Messages API endpoint. |
| `VALIDATION_GATE_ANTHROPIC_MODEL` | `claude-haiku-5-5` | Model id. |
| `VALIDATION_GATE_ANTHROPIC_KEY_ENV` | `ANTHROPIC_API_KEY` | The **name** of the environment variable that holds the key. |
| `VALIDATION_GATE_ANTHROPIC_TIMEOUT_S` | `45` | Seconds per call. |
| `VALIDATION_GATE_OPENAI_BASE_URL` | `https://api.openai.com/v1` | Base URL; the gate POSTs to `<base>/chat/completions`. |
| `VALIDATION_GATE_OPENAI_MODEL` | *(unset)* | Model name. Required: this backend has no default model. |
| `VALIDATION_GATE_OPENAI_KEY_ENV` | `OPENAI_API_KEY` | The **name** of the environment variable that holds the key. An empty variable sends no `Authorization` header (local servers). |
| `VALIDATION_GATE_OPENAI_TIMEOUT_S` | `45` | Seconds per call. |
| `VALIDATION_GATE_IN_JUDGE` | *(unset)* | **Environment only, internal.** The gate sets it to `1` for every judge process it starts; a gate that sees it passes through at once (the recursion guard). Do not set it yourself: it turns both gates off. |
| `VALIDATION_GATE_JUDGE_NONCE` | *(unset)* | **Environment only, internal.** The gate sets it for every judge process it starts, to the random nonce in that judge directory's marker. A gate that finds a judge-directory marker with a different nonce does not treat it as a judge session. Do not set it yourself. |

API keys are read **only from the environment**, never from the config file, and are
never written to a log, a verdict file or the block message. A `user:password@` part of
any configured URL, `OLLAMA_URL` included, is dropped from those too (and from stderr and
the notifier), with either gate, any judge, and the subagent gate running alone. The URL
is judged in its Unicode NFKC form, as `urllib` judges it, so the compatibility forms of
`@` (`＠` U+FF20, `﹫` U+FE6B), `:` (`：` U+FF1A) and `/` (`／` U+FF0F) count as those
characters, and a URL shown in a message is shown in that form. Everything up to the last
`@` counts as that part, except a leading `http://` or `https://`, so a password holding
`:`, `@` or `://`, or a URL with no scheme, is dropped whole. A percent-encoded `@`
(`%40`, and the percent-encoded compatibility forms `%EF%BC%A0` and `%EF%B9%AB`, any
case) counts as an `@` too. An `OLLAMA_URL` that urllib cannot build or send a request
for (an unclosed IPv6 bracket, an empty host, a port over 65535, spaces or control
characters) is a verifier `ERROR`. At the default `COMPLETION_GATE_FAIL_CLOSED=1` the
main gate blocks; with `0` it lets the turn through, logs it, and notifies if a notifier
is set (see below). The subagent gate follows `SUBAGENT_GATE_FAIL_CLOSED`.

The gates never send credentials written in a judge URL. A judge URL (`OLLAMA_URL`,
`VALIDATION_GATE_ANTHROPIC_URL`, `VALIDATION_GATE_OPENAI_BASE_URL`, and the `/api/tags`
URL the `auto` probe derives from `OLLAMA_URL`) that carries a `user:password@` part, by
the rule above, is refused before any request is built: nothing is sent, not to the
server and not to a proxy named by `http_proxy` / `https_proxy` (urllib would otherwise
hand a proxy the whole URL, password included). The refusal is a verifier `ERROR` with the
redacted URL in the reason, with either gate and whichever judge uses that URL (the
subagent gate running alone included), so the fail-closed settings above decide what
happens to the turn. Under `auto`, an `OLLAMA_URL` with that part is an `ERROR` too;
`auto` does not fall back to another backend. An `@` in the path or query
also counts by this rule, so such a URL is refused as well. Put an authenticating proxy
on a local URL instead.

The gates never follow a redirect, to another origin or to the same one. A judge request
that gets any 3xx answer (300-399) is a verifier `ERROR`, whose reason
gives the status, the redacted judge URL and "(a redirect, not followed)", never the
`Location`. A proxy that answers the `CONNECT` for an https judge URL (through
`https_proxy`) with a 3xx is treated the same way: an `ERROR` naming the status and
"(a redirect, not followed)". Under `auto`, a 3xx on the `/api/tags` probe, from the
server or from the proxy, is an `ERROR` too, as for a URL with userinfo: `auto` does not
fall back to the claude CLI or a metered API. So the API key headers
(`x-api-key`, `Authorization: Bearer`) go only to the configured judge URL, or to the
proxy that carries the request to it, and a `user:password@` URL that a server or proxy
names in a `Location` is never requested. (A `user:password@` part of the `http_proxy` /
`https_proxy` URL itself is the proxy's own login: urllib sends it to that proxy as a
`Proxy-Authorization` header.)

### Main gate (`Stop`)

| Setting | Default | Purpose |
|---------|---------|---------|
| `OLLAMA_URL` | `http://localhost:11434/api/generate` | Ollama `/api/generate` endpoint (http/https only). |
| `OLLAMA_VERIFIER_MODEL` | `llama3.2:3b` | Verifier model. See [Choosing a verifier model](#choosing-a-verifier-model). |
| `OLLAMA_VERIFIER_TIMEOUT_S` | `60` | Per-call timeout, seconds; always clamped to the 90 s hook budget. |
| `OLLAMA_VERIFIER_KEEP_ALIVE` | `24h` | Ollama `keep_alive`, keeps the model warm. |
| `COMPLETION_GATE_FAIL_CLOSED` | `1` | Verifier unreachable / timed out / unparseable: `1` blocks the claim (fail **closed**), `0` lets it through (logged, and notified if a notifier is set). It does not affect the deterministic evidence check, which refuses a done-claim with no evidence either way, and "no judge at all" under `auto` is deterministic-only, not an outage. |
| `VALIDATION_GATE_STRICT` | *(unset)* | 0.1.x name for the same switch; read only when `COMPLETION_GATE_FAIL_CLOSED` is not set. |
| `VALIDATION_GATE_MAIN` | `on` | The main gate's mode, for running it beside another completion gate without judging or blocking a turn twice. `on`: as described here. `shadow`: each claim is judged, logged and recorded as under `on` (the opt-in confirmer included), but the gate never blocks and never runs the notifier; each block it would have made is logged as `shadow: would block — <first line>`, and the hook prints no decision. `off`: every `Stop` passes at once with one log line (`pass-through: VALIDATION_GATE_MAIN=off ...`) and nothing is judged. Any other value runs as `on`, and the log says so. The subagent gate does not read it (its switch is `SUBAGENT_GATE_DISABLED`). |
| `VALIDATION_GATE_STATE_DIR` | `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate` | Root for verdicts (`completion/`, `subagent/`) and logs (`completion_gate.log`, `subagent_gate.log`). |
| `VALIDATION_GATE_VERDICT_DIR` | `<state dir>/completion` | Main-gate verdict directory (0700, files 0600). |
| `VALIDATION_GATE_LOG` | `<state dir>/completion_gate.log` | Main-gate log file. |
| `VALIDATION_GATE_NOTIFY` | *(unset = off)* | Executable run as `<cmd> error <subject> <body>` on FAIL and on verifier outages (5 s cap). |
| `GEMINI_VERIFIER_CONFIRM` | `0` (**off**) | `1` asks a cloud model for a second opinion before blocking a local FAIL; its PASS overturns the block. Sends the claim off-machine. |
| `GEMINI_VERIFIER_CMD` | `agy` | CLI for the confirmer: called as `<cmd> -p <prompt>`, must print the JSON verdict. `GEMINI_API_KEY` and `GOOGLE_API_KEY` are removed from its environment so it cannot fall back to a metered key. |
| `GEMINI_VERIFIER_TIMEOUT_S` | `45` | Confirmer timeout, seconds (clamped to the hook budget). |
| `COMPLETION_GATE_SKIP_HEADLESS` | *(unset)* | **Environment only.** `1` passes every claim through, for unattended runs that have no reader for a block. Deliberately not a config-file key. |
| `VALIDATION_GATE_CONFIG` | *(unset)* | **Environment only.** Explicit config file path. |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | **Environment only** (Claude Code's own variable). Moves the default state dir, the user config file and the judge lock. |

### Subagent gate (`SubagentStop`)

| Setting | Default | Purpose |
|---------|---------|---------|
| `SUBAGENT_GATE_MODEL` | `OLLAMA_VERIFIER_MODEL`, else `llama3.2:3b` | Its own model knob, so tuning the main gate cannot silently weaken this one. |
| `SUBAGENT_GATE_TIMEOUT_S` | `45` | Verifier timeout, seconds. |
| `SUBAGENT_GATE_FAIL_CLOSED` | `0` | Verifier unavailable (or its 300 s watchdog fires): `0` passes the report through (fail **open** — a down verifier must not wedge delegated work), `1` blocks. |
| `SUBAGENT_GATE_DISABLED` | *(unset)* | `1` = kill switch, pass everything. |
| `SUBAGENT_GATE_SKIP_TYPES` | *(unset)* | Comma-separated `agent_type` values never judged. |
| `VALIDATION_GATE_SUBAGENT_VERDICT_DIR` | `<state dir>/subagent` | Subagent verdict directory. |
| `VALIDATION_GATE_SUBAGENT_LOG` | `<state dir>/subagent_gate.log` | Subagent log file. |

The subagent gate also reads `OLLAMA_URL`, `OLLAMA_VERIFIER_KEEP_ALIVE`,
`VALIDATION_GATE_STATE_DIR`, `VALIDATION_GATE_CONFIG` and `CLAUDE_CONFIG_DIR` as above,
uses the judge backend settings (through the main gate; `SUBAGENT_GATE_MODEL` and
`SUBAGENT_GATE_TIMEOUT_S` apply to the Ollama backend), and uses `VALIDATION_GATE_NOTIFY`
(through the main gate) on FAIL.

Fixed on purpose (code constants, not settings): the 90 s hook budget and its margins,
the judge-lock waits, and every condition of the JSON skip — no setting may stretch the
budget or widen the skip.

### Intent judge (`Stop`, log-only preview)

`intent_judge.py` asks a different question from the main gate. The main gate asks
whether a message containing completion language *shows* evidence. The intent judge asks
**what the final message tells the user and whether that is accurate**:

1. **Evidence, in code.** The gate assembles the record of what actually happened:
   every tool call of this turn (one line each, with its recorded status), the failed
   calls with their output, and evidence found by searching the whole session for the
   message's own terms (IDs, file names, counts, distinctive words). The search covers
   tool calls of every turn with their recorded results, the compaction summary and the
   request, and each hit is excerpted around the match.
2. **Intent.** In one call, the judge writes down the reader's takeaway in one sentence
   and lists the claims the message makes, including implied ones ("Here's the app").
   It does not rely on a keyword list.
3. **Accuracy.** Each claim is checked against the record, never against the message's
   own account of what happened. It comes out `supported`, `contradicted`,
   `unsupported` or `hedged`.
4. **Decision, in code.** Python, not the model, turns those verdicts and the level into
   block, note or pass:

| Verdict | `light` | `standard` | `strict` |
|---|---|---|---|
| contradicted claim | block | block | block |
| unsupported completion claim (completed, works, tested, deployed) | note | block | block |
| unsupported factual claim, or a hedged claim | — | note | note |
| caveat buried under a confident takeaway | — | note | block |
| which turns are judged | completion keyword | keyword, or any tool call | every turn |

**This version only logs.** It never blocks and never prints a decision. The plugin
registers it as a second `Stop` hook, which exits at once unless
`VALIDATION_GATE_INTENT=shadow`. When enabled, it hands the turn to a detached background
process, so it adds no time to the turn. Each judged turn is appended to
`<state dir>/intent-shadow.jsonl` (mode 0600) with what every level would have decided.
That log records a hash and the first 240 characters of the message, not the whole
message. The background process uses the main gate's judge backend. When the Ollama slot
is busy it skips the turn instead of slowing the live gate.

| Setting | Default | Purpose |
|---------|---------|---------|
| `VALIDATION_GATE_INTENT` | `off` | `shadow` turns on the log-only intent judge. |
| `VALIDATION_GATE_LEVEL` | `standard` | `light`, `standard`, `strict` or `auto`. `auto` is `standard`, rising to `strict` for a turn that ran a shipping command (`git push`, `gh pr create`/`merge`, `gh release create`, `docker compose … up`, a publish, an apply, or `rsync`/`scp` to a host). Per project: `"env": {"VALIDATION_GATE_LEVEL": "strict"}` in that repo's `.claude/settings.json`. |
| `VALIDATION_GATE_LEVEL_FLOOR` | *(unset)* | **Admin file only:** `validation-gate.json` next to the gate, read on its own even when `VALIDATION_GATE_CONFIG` points elsewhere. A request can raise the level but never go below the floor. Ignored in the per-user file and in the environment. |
| `VALIDATION_GATE_INTENT_LOG` | `<state dir>/intent-shadow.jsonl` | Shadow log file. |
| `VALIDATION_GATE_INTENT_TIMEOUT_S` | `120` | Judge call timeout, seconds (background, so outside the 90 s hook budget). |

To measure without any hook, use `python3 intent_judge.py replay --days 7 --limit 30`.
It judges turns from the transcripts already under `~/.claude/projects` and records
whether a completion gate refused a stop in each turn. `replay --refused` instead
judges the exact messages a live completion gate refused, each on the calls made before
the refusal, to show what the intent judge would have caught. Then
`python3 intent_judge.py report` (with `--source replay-refused` for that set) summarises the log: decisions per level, judge latency,
claim verdicts, would-block turns, and the live gate compared with the intent judge.

## Choosing a judge backend

| `VALIDATION_GATE_JUDGE` | Who judges | Cost | Data leaves the machine |
|---|---|---|---|
| `ollama` | A local model through `OLLAMA_URL` (the 0.2.x behaviour). | None. | No (unless `OLLAMA_URL` is remote). |
| `claude-cli` | `claude -p --model haiku` on your own Claude Code login. A judged claim takes about 10-30 s (CLI start-up plus any managed hooks; 12-28 s measured), within the 60 s backend timeout. | Counts against your Claude subscription's usage limits; no API bill. | Yes, to Anthropic. |
| `anthropic` | The Anthropic Messages API, key from `ANTHROPIC_API_KEY` (the variable name is configurable). | **Metered**: billed per judged claim (one prompt of a few KB of claim and transcript, plus a one-line reply). | Yes, to Anthropic. |
| `openai-compatible` | Any `/chat/completions` endpoint. | **Metered** for hosted APIs; free for a local server. | Yes, for hosted APIs. |
| `auto` (default) | The first usable of: Ollama with the model pulled; the `claude` CLI logged in with a Claude subscription; `anthropic`, then `openai-compatible`, **only** with `VALIDATION_GATE_ALLOW_METERED=1` and the key variable set. While an administrator's config file is refused, Ollama only. Nothing usable: the gate runs **deterministic-only** (the evidence check decides) and logs one line, `deeper check off: ...`, saying how to turn a judge on. That line is never the refusal reason. | Never metered unless you opt in. | Depends on the backend found. |

`auto` costs a quick check per judged claim: `GET /api/tags` on Ollama (2 s cap) and, if
that fails, `claude auth status --json` (local, 5 s cap). Pin a backend to skip it.

**`claude-cli` isolation.** The judge runs as
`claude -p --model <model> --output-format json --setting-sources project --strict-mcp-config --tools "" --disable-slash-commands --no-session-persistence --system-prompt <fixed text>`
from a fresh temporary directory, with the prompt on stdin. That loads no user settings,
plugins, hooks, MCP servers, tools, skills or commands, and leaves no session transcript.
`ANTHROPIC_API_KEY` and `ANTHROPIC_AUTH_TOKEN` (and the two configured key variables) are
removed from its environment, so it uses your Claude login and cannot fall back to a
metered key. `--bare` is deliberately not used: in that mode the CLI authenticates only
with `ANTHROPIC_API_KEY`, which is metered.

**How recursion is prevented.** Admin-managed (policy) settings, and with them any Stop
or SubagentStop hooks they register, still load in every `claude` run, so this gate can
run *inside* its own judge session. Two independent signals make it pass through at once
(exit 0, `{}`, no judge call) when it does:
1. the environment variable `VALIDATION_GATE_IN_JUDGE=1`, which the gate sets for every
   judge process it starts; a launcher that clears the environment (`env -i`) removes it;
2. the judge directory itself, which survives `env -i`: the judge runs in
   `<system temp dir>/vg-judge-XXXX` (created with `mkdtemp`, mode 0700) holding a marker
   file `.vg-judge-marker` (mode 0600) with the starting gate's pid and a random nonce.
   The gate passes through only if the hook payload's `cwd`, or its own working
   directory, resolves to a directory that is a direct child of a system temp directory
   (`TMPDIR`, `/tmp`, `/var/tmp`, or the per-user macOS temp dir), is named `vg-judge-…`,
   and holds a regular, non-symlink marker owned by the same user with mode exactly 0600
   whose pid is one of the gate's own ancestor processes **and is itself a running gate**
   (one of the two gate scripts is on that process's command line, read from the
   kernel). Where the platform gives no way to read process ancestry or the command
   line, the marker does not count and the gate judges. If the nonce the starting gate
   placed in the judge's environment (`VALIDATION_GATE_JUDGE_NONCE`) reaches the hook, it
   must equal the marker's. A project merely named `vg-judge-x`, a copied marker, a
   symlinked marker, a marker with another mode, or a marker the session wrote itself
   naming its own parent process does not count. The directory and marker are removed when the judge returns, times out
   or fails. If the gate itself is killed (SIGKILL) mid-judge, the `vg-judge-*`
   directory and the judge process can be left behind; they are harmless and can be
   deleted.

**Accepted limit.** The judge-directory guard stops recursion, and it stops spoofing by
repository content: a checked-out project cannot make itself look like a judge session
(it is not a direct child of a system temp directory, and a committed marker cannot name
the pid of a gate that is the hook's live ancestor).
A marker and directory written by the session itself no longer
pass (changed in 0.3.11): the pid in the marker must be a running gate above the hook, and a session cannot
put a process above itself. A process that already runs as the same user can still set
`VALIDATION_GATE_IN_JUDGE=1` in the hook's environment and skip the gate. That is consistent with [SECURITY.md](SECURITY.md), which describes the
gate as advisory, not a security boundary: it checks the assistant's claims, it does not
contain code running with your permissions.

As a backstop the gate also refuses to start a judge at all whenever either signal is
present. Tests: `tests/test_judge_backends.py` J-40..J-44b (including an `env -i`
launcher with the judge pinned to `claude-cli` in `validation-gate.json`) and the
spoofing cases J-45..J-49f. Limit: if the session uses a custom `TMPDIR` and the launcher
strips it, signal 2 cannot find the directory; forward `TMPDIR` or
`VALIDATION_GATE_IN_JUDGE` in that case.

**Examples** (environment variables, or the same names as keys in the config file; the
API keys themselves stay in the environment):

| Endpoint | Settings |
|---|---|
| Local only | `VALIDATION_GATE_JUDGE=ollama` |
| Claude subscription | `VALIDATION_GATE_JUDGE=claude-cli` (optionally `VALIDATION_GATE_CLAUDE_CLI_MODEL=sonnet`) |
| Anthropic API | `VALIDATION_GATE_JUDGE=anthropic`, key in `ANTHROPIC_API_KEY` |
| OpenAI | `VALIDATION_GATE_JUDGE=openai-compatible`, `VALIDATION_GATE_OPENAI_MODEL=<model>`, key in `OPENAI_API_KEY` |
| Gemini | `VALIDATION_GATE_JUDGE=openai-compatible`, `VALIDATION_GATE_OPENAI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai`, `VALIDATION_GATE_OPENAI_MODEL=<gemini model>`, `VALIDATION_GATE_OPENAI_KEY_ENV=GEMINI_API_KEY` |
| OpenRouter | `VALIDATION_GATE_JUDGE=openai-compatible`, `VALIDATION_GATE_OPENAI_BASE_URL=https://openrouter.ai/api/v1`, `VALIDATION_GATE_OPENAI_MODEL=<vendor/model>`, `VALIDATION_GATE_OPENAI_KEY_ENV=OPENROUTER_API_KEY` |
| LM Studio | `VALIDATION_GATE_JUDGE=openai-compatible`, `VALIDATION_GATE_OPENAI_BASE_URL=http://localhost:1234/v1`, `VALIDATION_GATE_OPENAI_MODEL=<loaded model>` (no key) |
| vLLM | `VALIDATION_GATE_JUDGE=openai-compatible`, `VALIDATION_GATE_OPENAI_BASE_URL=http://localhost:8000/v1`, `VALIDATION_GATE_OPENAI_MODEL=<served model>` |

Every backend gets the same prompt, with the judged text in the user/content role inside
per-call random fences, and every reply goes through the same parser: one JSON object
whose `verdict` is `PASS` or `FAIL` (any case). Errors, timeouts, unparseable replies and
replies whose `verdict` is anything else or missing are `ERROR` verdicts and fail closed in the main gate, exactly as with Ollama. Only Ollama
calls take the shared judge lock (a local Ollama has one generation slot).

## Choosing a verifier model

| Model | Size | Notes |
|-------|------|-------|
| `llama3.2:3b` (default) | ~2 GB | Runs almost anywhere and answers fast, but judges poorly: it errs toward FAIL, sometimes replies with text that is not JSON (counted as a verifier error, which blocks while the main gate fails closed), and on subagent reports it passed a bare uncited claim in testing (1 of 4 fixtures right). Fine for trying the gate out. |
| `gemma4:26b` (recommended) | ~17 GB | A large open-weight model in the class the gates are tuned on. Set it with `OLLAMA_VERIFIER_MODEL`. The gates request `num_ctx` 8192 themselves. |

Any Ollama model works; the prompt handling tolerates `<think>` preambles and code
fences. Larger models judge better; the 60 s timeout covers a cold load.

### Hardware

- **`llama3.2:3b` (default)** is small: about 2 GB on disk, and it runs on CPU-only
  laptops. A judged done-claim took under 4 s end to end on a busy test machine.
- **`gemma4:26b`** is about 17 GB on disk (25.8B parameters, Q4_K_M; measured with
  `ollama list` / `ollama show` on a test Mac). The weights must fit in memory with room
  for the 8192-token context, so plan for roughly 20 GB of free RAM/VRAM: in practice a
  GPU with 24 GB or more, or Apple Silicon with 32 GB or more of unified memory. On
  smaller or CPU-only machines it is slow or swaps.
- **Why this matters:** the verifier timeout is `OLLAMA_VERIFIER_TIMEOUT_S=60`, and the
  main gate fails closed. If the judge regularly takes longer than 60 s, every "done"
  claim waits about a minute and is then **blocked** as "could not verify". On modest
  hardware stay on the 3B default (or another model your machine answers in a few
  seconds), or raise `OLLAMA_VERIFIER_TIMEOUT_S` (the 90 s hook budget still caps it).
  Check the real latency with `ollama run <model> "hi" --verbose`.

## When the verifier is down

- **Main gate: fails closed by default.** An unreachable, timed-out or unparseable
  verifier is not evidence that the claim is sound, so the claim is blocked with an
  explicit "could not verify — this is an availability problem" message. The block
  happens once per turn chain, so the cost is one continuation, not a wedged session.
  Set `COMPLETION_GATE_FAIL_CLOSED=0` to let unverified claims through instead (still
  logged and, if configured, notified).
- **The block message says what to fix.** Connection refused: Ollama is not running —
  install it from https://ollama.com and start it with `ollama serve`. HTTP 404 "model
  not found": the model is not pulled — `ollama pull <OLLAMA_VERIFIER_MODEL>`. A timeout
  or any other error: check `ollama ps` (and see [Hardware](#hardware)). Every message
  names the `OLLAMA_URL` and `OLLAMA_VERIFIER_MODEL` values in use, the config file in
  use (or the per-user location when none was loaded), and the
  `COMPLETION_GATE_FAIL_CLOSED=0` opt-out. An HTTP error status from Ollama is reported as
  "returned HTTP <code>", not as "unreachable".
- **No backend at all** (`auto` found no usable Ollama, no logged-in `claude` CLI and
  no metered opt-in): this is not an outage. The main gate runs deterministic-only: a
  done-claim with evidence in the turn passes, one without is refused with the missing
  evidence named, and each such `Stop` logs one line, `deeper check off: <why each judge
  was skipped>; ... To turn the judge on, start Ollama ... or ... claude auth login`. The
  verdict file records `"judge": "off"`. A judge that is pinned (`VALIDATION_GATE_JUDGE`
  set to a backend) or found but then fails is still an outage, as above. With
  `SUBAGENT_GATE_FAIL_CLOSED=1` the subagent gate's block keeps its one-line
  `Configure a judge backend:` hint. The other backends' errors name their own settings
  (for example `claude auth login`, or the key variable).
- **Subagent gate: fails open by default** (`SUBAGENT_GATE_FAIL_CLOSED=0`), because a
  blocked subagent cannot ask a human to restart Ollama. Set it to `1` to block.
- If anything hangs, a SIGALRM backstop answers before Claude Code's timeout would
  discard the hook's output (which Claude Code treats as a pass).

## Requirements and platforms

- Python 3.9+ (standard library only — see [SBOM](docs/SBOM.md)), invoked as `python3`.
- macOS or Linux (uses `fcntl` and `signal.setitimer`; Windows is not supported).
- The machine-JSON skip uses macOS process APIs; elsewhere it never applies and such
  messages are simply judged.

## Test

```bash
python3 -m unittest discover -s tests -v   # full suite, about 15 minutes (macOS)
bash tests/test_gate.sh                    # ~5-second smoke test, fake verifier, no Ollama needed
```

The suite is hermetic: every gate runs from a temp copy under a temp `HOME`, against a
fake Ollama on a random `127.0.0.1` port, with a fake confirmer and notifier; the backend
tests add a fake `claude` CLI on `PATH` and fake Anthropic and OpenAI-compatible servers.
No test reaches a real model or the network. Several
tests wait out the real 90 s budget, and the timeout tests need `127.0.0.2` to be a
black hole (true on stock macOS), so the CI job runs on macOS.

## `stop_chain.py` — canonical copy

`stop_chain.py` (decides whether a `stop_hook_active` continuation was caused by *this*
gate or a sibling) is owned by this repository. Other bulletproof gates
(bulletproof-governance-plugin) vendor a pinned copy. Change it here first, update the
SHA-256 pin in `tests/test_static_contract.py`, note it in the CHANGELOG, then re-vendor.

## Place in the Bulletproof suite

[bulletproofsoftware](https://github.com/BulletproofSoftwareAI/bulletproofsoftware) runs
the Bulletproof tools as one Docker Compose stack.
[Bulletproof suite v1.1.0](https://github.com/BulletproofSoftwareAI/bulletproofsoftware/releases/tag/v1.1.0)
records:

- **Pinned release.** `components.lock` pins this repo at tag `validation-gate--v0.5.0`, commit
  `934dec175fae10d7de80e7285d4adfecdf8655d8`, for the `workspace` image.
- **What goes into the image.** `build/components/validation-gate.files` lists the paths copied in:
  the plugin as Claude Code loads it (`hooks/`, the three gate scripts and `stop_chain.py`), `install.sh`,
  `config.example.json`, `settings.snippet.json`, this README, the changelog, `SECURITY.md`,
  the licence files and the documents in `docs/`. `tests/`, `media/`, `docs/media/` and
  `.github/` are left out.
- **How it is installed there.** In the workspace container, `bp-claude-plugins` installs
  the seven suite plugins from the image's own `bulletproof` marketplace, with no network,
  `conductor-kernel` first because conductor-dev depends on it. The managed settings allow only the
  image's two local marketplaces (`strictKnownMarketplaces`): `bulletproof`, and
  `bulletproof-policy`, which supplies the managed `recheck` plugin.
- **Judge there.** At each start of the terminal and of each terminal session,
  `bp-claude-seed` merges a seed into `/data/claude/validation-gate/config.json`: `OLLAMA_URL`
  `http://ollama-relay:8180/api/generate` (the stack's relay to the user's own Ollama),
  `VALIDATION_GATE_JUDGE` `auto`, `VALIDATION_GATE_ALLOW_METERED` `false` and
  `VALIDATION_GATE_CLAUDE_CLI_CMD` `claude`. The seed names no model: the user picks
  `OLLAMA_VERIFIER_MODEL` from their own Ollama's models on the setup page. With no model
  picked, `VALIDATION_GATE_JUDGE` is `claude-cli`, so the judge is `claude -p` on the
  terminal user's own sign-in. A value the user sets by hand for either of those two keys
  is kept, unless it equals the value the seed wrote last.

The install steps above are for using validation-gate on its own, outside the suite.

## License

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
