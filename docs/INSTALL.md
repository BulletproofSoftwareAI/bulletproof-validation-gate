# Install

`bulletproof-validation-gate` is a set of standard-library Python scripts wired into
Claude Code as a `Stop` hook and a `SubagentStop` hook. There is **nothing to
`pip install`**. The only runtime requirement is a judge backend: a local
[Ollama](https://ollama.com) serving a verifier model, or the Claude Code CLI logged in
with a Claude subscription, or an API you opt in to (README "Choosing a judge backend").

## Requirements

| Requirement | Notes |
|-------------|-------|
| **Python 3.9+** | CPython, invoked as `python3`; standard library only. |
| **macOS or Linux** | The gates use `fcntl` and `signal.setitimer`; Windows is not supported. |
| **Claude Code** | Fires the hooks and honours `{"decision":"block"}`. |
| **A judge backend** | Ollama (local), or the `claude` CLI logged in with a Claude subscription, or an opt-in API. Recommended, not required: with none, the main gate runs its deterministic evidence check alone (a done-claim needs a command with its output, a test result, a URL with a status or a file:line in the turn) and logs one `deeper check off` line saying how to turn the judge on; see [ADMINISTRATOR.md](ADMINISTRATOR.md#when-the-verifier-is-down). |

## 1. Give the gate a judge

The default backend, `auto`, uses Ollama if it is running with the model pulled, else the
`claude` CLI if it is logged in with a Claude subscription (`claude auth login`). To use
only Ollama, set `VALIDATION_GATE_JUDGE=ollama`; for the other backends see the README
"Choosing a judge backend". For Ollama:

Install Ollama from <https://ollama.com>, then pull a model:

```bash
ollama pull llama3.2:3b     # the default: ~2 GB, fast, a weak judge
ollama pull gemma4:26b      # recommended: ~17 GB, a much better judge
```

Confirm Ollama is serving:

```bash
curl -s http://localhost:11434/api/tags | head -c 200
```

See the README's [Choosing a verifier model](../README.md#choosing-a-verifier-model).

## 2a. Install as a Claude Code plugin (recommended)

```
/plugin marketplace add BulletproofSoftwareAI/bulletproof-marketplace
/plugin install validation-gate@bulletproof
```

This installs the gate only, from the Bulletproof plugin catalog; `validation-gate@bulletproof` is
its one install name, alone or with the rest of the suite. (This repository is also a single-plugin
marketplace for development, which installs as `validation-gate@bulletproof-validation-gate`.)

The plugin's `hooks/hooks.json` registers both hooks with `${CLAUDE_PLUGIN_ROOT}` paths
and `"timeout"` values in seconds (`90` for `Stop`, `330` for `SubagentStop`). Updates
arrive with `/plugin update`; read [CHANGELOG.md](../CHANGELOG.md) for config migrations.

To change a setting, create `~/.claude/validation-gate/config.json` (mode 0600 or 0644,
not group/world-writable), for example:

```json
{ "OLLAMA_VERIFIER_MODEL": "gemma4:26b" }
```

Do not edit files inside the plugin's install directory: updates replace it.

## 2b. Manual install (no plugin system, or managed settings)

```bash
git clone https://github.com/BulletproofSoftwareAI/bulletproof-validation-gate.git
cd bulletproof-validation-gate
./install.sh        # prints the hook snippet with absolute paths filled in
```

Add the printed `"Stop"` and `"SubagentStop"` arrays to the `"hooks"` section of
`~/.claude/settings.json` (or your `managed-settings.json`).
[`settings.snippet.json`](../settings.snippet.json) has the same structure with a
placeholder path. Keep `completion_claim_gate.py`, `subagent_completion_gate.py` and
`stop_chain.py` in one directory: they import each other from there. On `main` (after
0.5.0) keep the `vendor/` directory next to them too: without it the `Stop` gate refuses
every done-claim.

> **Timeouts are seconds.** Claude Code's hook `timeout` is in seconds
> ([hooks reference](https://code.claude.com/docs/en/hooks), "Common fields"). The
> `Stop` entry must be at least `90` (the gate's internal budget); a hook killed at its
> timeout produces no output, which Claude Code treats as a pass. 0.1.x documented
> `35000`, which is about ten hours — replace it.

### Hardened installs (managed settings, `env -i` launchers)

Some setups copy hooks into a root-owned directory and run them through a launcher that
clears the environment. Then:

- Put settings in `validation-gate.json` **next to the gate scripts** (root-owned, so
  the session being gated cannot edit it). It wins over the user's
  `~/.claude/validation-gate/config.json`, because only the first config file found is
  read. List the settings the environment must not change under `"locked"` (README
  "Configuration").
- Pass the variables your judge backend needs:

  | Backend | The launcher must pass | Notes |
  |---|---|---|
  | `ollama` | `HOME` | Put `OLLAMA_URL` / `OLLAMA_VERIFIER_MODEL` in `validation-gate.json`. |
  | `claude-cli` | `HOME`, and a `PATH` that finds `claude` (or set `VALIDATION_GATE_CLAUDE_CLI_CMD` to its full path in `validation-gate.json`) | On macOS (where this was measured) the CLI finds its login only when `USER` is set (`env -i HOME=… PATH=… claude auth status --json` reports `"loggedIn": false`; adding `USER` makes it `true`; `LOGNAME` alone does not). The gate fills a missing `USER` / `LOGNAME` for the judge from the password database for its own uid and copies nothing else in. Forward `TMPDIR` if your sessions set a custom one, and `VALIDATION_GATE_IN_JUDGE` if you can (see "How recursion is prevented"). |
  | `anthropic` / `openai-compatible` | `HOME`, and the key variable (`ANTHROPIC_API_KEY` / `OPENAI_API_KEY`, or the names set in `VALIDATION_GATE_*_KEY_ENV`) | Keys are read only from the environment, never from the config file. |
  | `auto` | the union of the backends it may reach | Pin a backend in `validation-gate.json` instead. |

- If the judge is `claude-cli` (or `auto` can reach it), forward
  `VALIDATION_GATE_IN_JUDGE` through the launcher if you can. Even when the launcher
  strips it, the gate recognises its own judge session by the judge directory's marker
  (README "How recursion is prevented"), so a gate inside a judge session never starts
  another judge. Also forward `TMPDIR` if your sessions set a custom one.
- Optional extension modules are loaded only from `_vendor/harness/` next to the
  scripts: `emit.py` (`emit(category, type, payload, source=, correlation_id=)`, a
  telemetry sink) and `gates.py` (`verify(session_id)`, pre-registered acceptance
  tests checked before the model is asked). Neither exists in a plain install.
- `tests/test_hook_registration.py` checks a managed-settings registration of the
  gates, if this machine has one, for timeouts that would undercut the 90 s budget
  (set `VALIDATION_GATE_MANAGED_SETTINGS` to check a file elsewhere).

## 3. Verify the install

```bash
bash tests/test_gate.sh
```

Expected last line: `smoke_hooks: 9/9 passed`. It runs both hook scripts with
sample payloads against a fake verifier (no Ollama needed): pass-through, block on a
FAIL verdict, pass on PASS, fail-closed main gate and fail-open subagent gate when the
verifier is down, and 0700 verdict storage.

Against your real Ollama:

```bash
echo '{"session_id":"try-1","last_assistant_message":"Done. Everything is fixed and working."}' \
  | python3 completion_claim_gate.py
# -> {"decision": "block", "reason": "COMPLETION-CLAIM GATE refused ..."}

echo '{"last_assistant_message":"Here is the plan for the next step."}' \
  | python3 completion_claim_gate.py
# -> {}   (no completion language: the verifier is not called)
```

## Upgrading from 0.1.x

See [CHANGELOG.md](../CHANGELOG.md#020--2026-10-29). In short: change the
`Stop` timeout from `35000` to `90`, add the `SubagentStop` hook, and note that the main
gate now **fails closed** when the verifier is down and stores verdicts under
`~/.claude/validation-gate/completion/` instead of `.../verdicts/`.

## Uninstall

Plugin: `/plugin uninstall validation-gate`. Manual: remove the two hook entries you
added. Optionally delete `~/.claude/validation-gate/` (verdicts, logs, your config).
The judge lock lives at `~/.claude/state/judge-lock/`.

---

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).
