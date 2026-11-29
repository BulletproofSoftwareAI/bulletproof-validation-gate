This briefing document describes bulletproof-validation-gate 0.3.12 in Bulletproof suite v1.0.0, released 2026-11-28, public at github.com/BulletproofSoftwareAI/bulletproof-validation-gate, open for anyone to install.

# Briefing Document: bulletproof-validation-gate 0.3.12

## Executive Summary

`bulletproof-validation-gate` is a Claude Code plugin containing two hooks—`Stop` and `SubagentStop`—that function as an adversarial completion verifier. AI coding assistants routinely issue completion statements such as "Done!", "Fixed!", or "All working!" without supplying observable proof. This plugin intercepts those claims and routes them to a judge model whose single directive is to **disprove** the claim. If the assistant fails to cite concrete, user-observable evidence, the turn is blocked and the assistant is forced to re-engage to produce proof.

As of Bulletproof suite release **v1.0.0** (released 2026-11-28), `bulletproof-validation-gate` is included at version **0.3.12** (git tag `validation-gate--v0.3.12`, tagged 2026-11-14). All repositories are public on GitHub under the organization `BulletproofSoftwareAI`, published by Bulletproof Software (`bulletproofsoftware.ai`), and installation is open to everyone.

---

## Detailed Analysis of Key Themes

### 1. System Architecture and Core Purpose
AI coding assistants often generate false positive declarations of task completion. `bulletproof-validation-gate` addresses this by placing automated verification gates directly in the assistant's execution workflow:
* **Stop Hook (`completion_claim_gate.py`):** Intercepts and evaluates the main session's final message at the end of a turn.
* **SubagentStop Hook (`subagent_completion_gate.py`):** Evaluates a subagent's final report before the orchestrating agent can relay it, holding subagents to a stricter standard requiring checkable citations.

### 2. Operational Lifecycle of a Turn
1. **Regex Pre-filter:** The gate scans the final assistant message for completion keywords (`done`, `fixed`, `resolved`, `complete`, `completed`, `all set`, `working`, `deployed`, `in place`, `should resolve`, `should work`, `should fix`, `this closes`, `up and running`, `good to go`, `ready to`, `ready for`, `verified`). If no completion language is matched, the gate returns `{}` immediately (fast pass-through).
2. **Adversarial Evaluation:** If completion language is detected, the gate extracts the claim along with a transcript excerpt (`claim_excerpt`, head, tail, and window around completion language up to ~8,000 characters) and sends it to the configured judge backend enclosed in per-call random fences.
3. **Verdict Contract:**
   * **PASS Requirements:** A specific testable subject, cited observable evidence (file paths, command output, URLs, timestamps, test results), and evidence matching the claim (or explicit marking as "pending verification").
   * **FAIL Triggers:** Bare declarations, evidence mismatching the claim, future work presented as completed, or citing code authoring as proof. On `FAIL`, the hook returns `{"decision":"block","reason":"..."}`, surfacing the refutation to the assistant.
4. **Audit Logging:** Every invocation writes a private (0600) JSON verdict file and appends a log entry.

### 3. Design and Safety Properties
* **Zero Third-Party Dependencies:** Built exclusively with the Python 3.9+ standard library (`json`, `os`, `re`, `subprocess`, `fcntl`, `urllib`, `unicodedata`, etc.) with no external PyPI packages, virtual environments, or container runtime requirements.
* **Loop Safety:** Employs `stop_chain.py` to prevent infinite blocking loops. A gate blocks at most once per turn chain and will not re-block its own continuation (while ensuring a block by a sibling Stop gate does not exempt it).
* **Execution Budget & Backstop:** Enforces a 90-second internal budget with a hard `SIGALRM` backstop armed 3 seconds before the deadline to output a fail-closed block before Claude Code can time out and silently pass an unverified claim. The subagent gate includes a 300-second watchdog.
* **Judge Lock:** Uses an owner-only `flock` file (`~/.claude/state/judge-lock/ollama-judge.lock`) to serialize calls to local Ollama endpoints.
* **Process Isolation & Recursion Protection:**
  * Sets `VALIDATION_GATE_IN_JUDGE=1` in the judge environment.
  * Creates a secure temporary directory (`<tmp>/vg-judge-XXXX`, mode 0700) with a `.vg-judge-marker` (mode 0600) holding the gate PID and a random nonce (`VALIDATION_GATE_JUDGE_NONCE`). A gate checking its ancestry verifies that the marker's PID corresponds to a running gate process.
  * Runs `claude-cli` judges with isolated flags (`--setting-sources project --strict-mcp-config --tools "" --disable-slash-commands --no-session-persistence`) stripped of API key environment variables.
* **Privacy & Security Boundaries:**
  * API keys are read strictly from environment variables and never written to config files, logs, verdict files, or block messages.
  * URL credentials (`user:password@`) in judge URLs are scrubbed and refused before request construction, generating a verifier `ERROR`. Unicode NFKC normalization ensures percent-encoded (`%40`, `%EF%BC%A0`, `%EF%B9%AB`) and compatibility forms (`＠`, `﹫`, `：`, `／`) are correctly redacted and refused.
  * Redirects (HTTP 3xx) are never followed; receiving a 3xx status or a proxy CONNECT 3xx results in a verifier `ERROR` with `(a redirect, not followed)`.

### 4. Installation
Installation is performed via the Claude Code plugin catalog:
1. Add the marketplace catalog and install the plugin:
   ```bash
   /plugin marketplace add BulletproofSoftwareAI/bulletproof-marketplace
   /plugin install validation-gate@bulletproof
   ```
2. Verify the installation using the bundled smoke test:
   ```bash
   bash tests/test_gate.sh
   ```
   *(Expected output: `smoke_hooks: 9/9 passed`)*

For manual or managed-settings installations, `./install.sh` generates the snippet for `~/.claude/settings.json` or `managed-settings.json`. Hook timeouts must be set in seconds: Stop requires `"timeout": 90` or higher; SubagentStop requires `"timeout": 330`.

### 5. Configuration and Administration

#### Configuration Resolution Order
1. Environment variables.
2. The first existing JSON config file from:
   1. Path specified in `VALIDATION_GATE_CONFIG`
   2. `validation-gate.json` located next to gate scripts (administrator/root-owned)
   3. `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json` (user config)
3. Shipped defaults.

*Note: Config files must be JSON objects ≤ 64 KiB and must not be group- or world-writable.*

#### Judge Backends (`VALIDATION_GATE_JUDGE`)
| Backend | Who Judges | Billed / Metered | Remote Network Calls |
| :--- | :--- | :--- | :--- |
| `ollama` | Local Ollama model via `OLLAMA_URL` | No | No (unless endpoint is remote) |
| `claude-cli` | `claude -p --model haiku` via Claude subscription | Uses Claude subscription | Yes (to Anthropic) |
| `anthropic` | Anthropic Messages API | **Metered** (billed per claim) | Yes (to Anthropic) |
| `openai-compatible` | `/chat/completions` endpoint | **Metered** for hosted APIs | Yes (for hosted APIs) |
| `auto` (default) | Ollama → `claude-cli` → Anthropic / OpenAI-compatible (only if `VALIDATION_GATE_ALLOW_METERED=1`) | No (unless opted in) | Depends on backend selected |

#### Verifier Down Handling
* **Main Gate (`Stop`):** Fails **closed** by default (`COMPLETION_GATE_FAIL_CLOSED=1`). If the verifier is unreachable, times out, or returns an unparseable response, the turn is blocked with an availability error message. Setting to `0` fails open.
* **Subagent Gate (`SubagentStop`):** Fails **open** by default (`SUBAGENT_GATE_FAIL_CLOSED=0`) so delegated background work is not wedged during verifier outages. Setting to `1` fails closed.

### 6. What is New in Version 0.3.12
Version 0.3.12 (released 2026-11-14, PR #3) addresses findings from the 2026-11-13 Low-findings triage:
* **Row 17 Fix (Confirms Parser Alignment):** When the optional cloud second opinion is enabled (`GEMINI_VERIFIER_CONFIRM=1`), the confirmer reply is now parsed through `parse_verdict_text` (the primary judge parser). If a confirmer wraps its verdict in surrounding prose or banner text instead of returning clean JSON, the response is logged as an error and the local `FAIL` stands (previously, it selected the last JSON object in the raw output).
* **Row 18 Fix (Agent Type Character Set Sanitization):** The `agent_type` field received from the hook payload is now sanitized in verdict filenames, judge prompts, and log lines. It is restricted strictly to the character set `[A-Za-z0-9:_.-]` (letters, digits, colon, underscore, dot, and hyphen) and capped at 64 characters. Any character outside this exact set is replaced by `_`. `SUBAGENT_GATE_SKIP_TYPES` continues to match against the original agent type as sent.
* **Row 19 Fix (Switch Pass-Through Logging):** When gates are bypassed via environment switches (`COMPLETION_GATE_SKIP_HEADLESS=1` or `SUBAGENT_GATE_DISABLED=1`), both gates now log a explicit pass-through line (`<SWITCH>=1 ... not judged`) prior to passing through.

---

## Important Quotes with Context

1. **"AI coding assistants love to say 'Done!', 'Fixed!', 'All working!' — often without actually showing you the evidence."**
   * *Context:* Appears in the README overview to define the core problem of unverified claims in AI-assisted software development that the plugin is built to solve.
2. **"find evidence this claim is unsupported — do NOT confirm, disprove."**
   * *Context:* The core prompt instruction sent to the judge model, establishing the adversarial evaluation posture.
3. **"An unverified claim is not a verified one."**
   * *Context:* Located in the Overview design principles, justifying why the main gate fails closed by default when verifiers experience outages or timeouts.
4. **"The gates never send credentials written in a judge URL."**
   * *Context:* Stated in the security and configuration section of the README, explaining the immediate refusal and redaction logic for URLs containing userinfo.
5. **"The gates never follow a redirect, to another origin or to the same one."**
   * *Context:* Documented in the 0.3.6 release notes and README, highlighting protection against credential leaks or SSRF via HTTP 3xx status codes.

---

## Actionable Insights

* **Model Selection for Production:** Upgrade from the lightweight default model (`llama3.2:3b`, ~2 GB) to the recommended model (`gemma4:26b`, ~17 GB) by setting `{ "OLLAMA_VERIFIER_MODEL": "gemma4:26b" }` in `~/.claude/validation-gate/config.json`. The 3B model frequently errs toward false `FAIL` blocks, whereas `gemma4:26b` significantly increases judging accuracy. Ensure the host system has at least ~20 GB of available RAM/VRAM.
* **Correct Plugin Installation:** Standardize deployments using the marketplace catalog command `/plugin marketplace add BulletproofSoftwareAI/bulletproof-marketplace` followed by `/plugin install validation-gate@bulletproof`.
* **Timeout Configuration in Settings:** Ensure manual or managed hook registrations declare timeouts strictly in seconds (`"timeout": 90` for `Stop`, `"timeout": 330` for `SubagentStop`). Values lower than 90 seconds will cause Claude Code to cancel the hook prematurely, causing unverified claims to pass.
* **Hardened Environment Pass-Throughs:** When running hooks under `env -i` launchers, place settings in `validation-gate.json` next to the script files (root-owned) and ensure the launcher forwards `HOME`, `PATH`, `USER`, `TMPDIR`, and `VALIDATION_GATE_IN_JUDGE`.
* **Agent Type Naming Compliance:** When configuring `SUBAGENT_GATE_SKIP_TYPES` or auditing subagent logs, ensure custom subagent types adhere to `[A-Za-z0-9:_.-]` to avoid character substitution in log outputs and verdict files.