# Briefing Document: bulletproof-validation-gate 0.3.12

Note: This document describes bulletproof-validation-gate 0.3.12 in Bulletproof suite v1.0.0, released 2026-11-28, public at github.com/BulletproofSoftwareAI/bulletproof-validation-gate, open for anyone to install.

---

## Executive Summary

**bulletproof-validation-gate** is a Claude Code plugin featuring two hooks—**Stop** (`completion_claim_gate.py`) for main assistant sessions and **SubagentStop** (`subagent_completion_gate.py`) for subagent reports. Its sole purpose is to act as an adversarial verifier that intercepts completion claims (e.g., "Done!", "Fixed!", "All working!") made by AI coding assistants. Rather than confirming claims, the gate routes the claim and transcript tail to a judge model prompted specifically to **disprove** the claim. If the claim lacks concrete, user-observable evidence, the turn is blocked, forcing the assistant to produce verifiable proof before concluding its turn.

As part of Bulletproof suite v1.0.0 (released 2026-11-28), version 0.3.12 (git tag `validation-gate--v0.3.12`, tagged 2026-11-14, source commit `b2a0d39`) is distributed under the Apache-2.0 license and is publicly available to all users on GitHub via the `BulletproofSoftwareAI` organization. The software relies strictly on the Python 3.9+ standard library, requiring no third-party package dependencies, pip installations, or background daemon services.

---

## Product Overview & Core Purpose

AI coding assistants frequently declare success without presenting supporting proof, burdening operators with manual quality assurance. `bulletproof-validation-gate` solves this by introducing automated, adversarial verification directly into the agent workflow execution loop.

### Primary Gate Components
*   **Stop (`completion_claim_gate.py`):** Intercepts the main assistant session's final message at turn end.
*   **SubagentStop (`subagent_completion_gate.py`):** Intercepts subagent final reports before they are relayed to the orchestrating agent. Subagents are held to a stricter bar requiring checkable citations (e.g., `file:line`, command and output, URL and status, or concrete identifiers like PIDs, container IDs, commit SHAs, or timestamps).

### Operational Philosophy
*   **Adversarial Verification:** The verifier is instructed to actively seek reasons why a claim is unsupported. Rubber-stamping is prohibited.
*   **Zero Third-Party Dependencies:** Designed with zero PyPI runtime or test dependencies to ensure stability and eliminate dependency drift within user environments.
*   **Local-First Privacy:** Operates entirely locally when configured with a local judge (such as Ollama at `http://localhost:11434`), ensuring no code or transcript data leaves the machine unless cloud backends or opt-in features are explicitly enabled.

---

## How It Works & Lifecycle of a Turn

### 1. Regex Pre-Filtering (Fast Path)
On every `Stop` or `SubagentStop` event, the gate scans the final message for completion language (case-insensitive, word-boundary matched):
`done`, `fixed`, `resolved`, `complete`, `completed`, `all set`, `working`, `deployed`, `in place`, `should resolve`, `should work`, `should fix`, `this closes`, `up and running`, `good to go`, `ready to`, `ready for`, `verified`.

If no completion language is detected, the hook immediately returns `{}` (pass-through) with zero verifier latency.

### 2. Adversarial Judgment
If completion language is found, the gate sends the claim excerpt (head, tail, and completion language window, up to ~8,000 characters) and a transcript tail to the configured judge backend enclosed in per-call randomized nonce fences. 

### 3. Verdict Evaluation Contract
A claim receives a **PASS** verdict only if it satisfies all three of the following conditions:
1.  **Specific, Testable Subject:** Clear statement of what was accomplished.
2.  **Cited Observable Evidence:** Concrete artifacts such as inspected file contents, executed commands and outputs, HTTP status codes, test execution results, or timestamps.
3.  **Matching Evidence or Explicit Caveat:** Evidence directly matches the claim, or the claim explicitly marks itself as "pending verification", "untested", or "awaiting next cycle".

A claim receives a **FAIL** verdict on bare declarations, mismatched evidence, treating future work as complete, or offering "I wrote the code" as proof.

### 4. Enforcement & Continuation
*   **PASS:** The turn ends normally.
*   **FAIL:** The gate returns `{"decision":"block","reason":"..."}`. Claude Code surfaces the refutation to the assistant, requiring it to re-engage and provide observable evidence or explicitly downgrade the claim.
*   **Loop Protection (`stop_chain.py`):** Each gate blocks at most once per turn chain. On a `stop_hook_active` continuation, the gate reads the transcript and allows the turn through if its own prior block caused the continuation. A block by a sibling gate does not exempt this gate.

---

## Design, Privacy & Safety Properties

### Fail-Closed vs. Fail-Open Defaults
*   **Main Gate (`COMPLETION_GATE_FAIL_CLOSED=1` default):** Fails **closed**. If the verifier is unreachable, times out, returns an unparseable response, or emits a verdict other than `PASS` or `FAIL`, the claim is blocked once with a explicit availability error message ("could not verify — availability problem"). Setting `COMPLETION_GATE_FAIL_CLOSED=0` switches it to fail open.
*   **Subagent Gate (`SUBAGENT_GATE_FAIL_CLOSED=0` default):** Fails **open**. If the verifier fails or its 300-second watchdog fires, subagent reports are allowed through by default to prevent wedging delegated background workflows. Setting `SUBAGENT_GATE_FAIL_CLOSED=1` enforces fail-closed behavior.

### Security Rails & Security Boundary Limits
*   **Prompt Injection Protection:** The judged text is classified as untrusted data, wrapped inside randomized per-call nonce fences, and placed in the user/content prompt role.
*   **Credential Refusal & Redaction:** API keys are read *only* from environment variables, never from config files. Passwords embedded in judge URLs (`user:password@`) are stripped from log lines, verdict files, block messages, stderr, and notifier outputs. Furthermore, any judge URL containing userinfo (including fullwidth, small, or percent-encoded forms such as `%40`, `%EF%BC%A0`, `%EF%B9%AB`) is refused *before* building or sending any network request, resulting in a verifier `ERROR`.
*   **No Redirect Execution:** Gates never follow HTTP redirects (300–399 status codes). A 3xx response from a judge origin or a proxy's `CONNECT` response generates a verifier `ERROR` naming the status and `(a redirect, not followed)`. Under `auto` mode, a redirected probe halts execution with an `ERROR` and does not fall back to other backends.
*   **Recursion Guards:** Prevents infinite loops when a `claude-cli` judge invocation loads user or project hooks. Two signals enforce immediate pass-through (`exit 0`, `{}`):
    1.  `VALIDATION_GATE_IN_JUDGE=1` environment variable set for child judge processes.
    2.  `vg-judge-XXXX` temporary directory guard (mode `0700`) holding `.vg-judge-marker` (mode `0600`). The gate verifies that the marker's PID is an actual running ancestor gate process matching `VALIDATION_GATE_JUDGE_NONCE`.
*   **Shared Judge Lock:** Calls to local Ollama judges are serialized via an owner-only flock file (`~/.claude/state/judge-lock/ollama-judge.lock`).
*   **Machine-JSON Skip (macOS):** Pure JSON final messages from genuine `claude -p` headless sessions bypass verification with a recorded audit entry (`SKIP_NONINTERACTIVE_JSON`).

---

## Installation & Setup

### Requirements
*   **Runtime:** CPython Python 3.9+ (standard library only).
*   **Operating Systems:** macOS or Linux (uses `fcntl` and `signal.setitimer`; Windows is unsupported).
*   **Host Platform:** Claude Code CLI.

### Recommended Installation (Claude Code Plugin)
1.  **Add Marketplace & Install Plugin:**
    ```bash
    /plugin marketplace add BulletproofSoftwareAI/bulletproof-validation-gate
    /plugin install validation-gate@bulletproof-validation-gate
    ```
    *Or via single-line shell command:*
    ```bash
    claude plugin install validation-gate --marketplace BulletproofSoftwareAI/bulletproof-validation-gate
    ```
2.  **Configure Recommended Model (Optional):**
    Create `~/.claude/validation-gate/config.json`:
    ```json
    { "OLLAMA_VERIFIER_MODEL": "gemma4:26b" }
    ```

### Manual / Managed Settings Installation
Clone the repository and run `./install.sh` to output absolute hook paths. Register the hook entries in `~/.claude/settings.json` or `managed-settings.json`:
*   **Stop Hook Timeout:** Must be $\ge 90$ seconds (shipped default: `90`).
*   **SubagentStop Hook Timeout:** Must be $\ge 300$ seconds (shipped default: `330`).

---

## Configuration & Administration

### Configuration Resolution Hierarchy
The gate resolves settings in the following strict order:
1.  **Environment Variable** (highest precedence).
2.  **JSON Config File** (first existing file found):
    *   Path in `VALIDATION_GATE_CONFIG` (environment variable only).
    *   `validation-gate.json` located next to gate scripts (administrator / root-owned).
    *   `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json` (user file).
3.  **Default Values** (lowest precedence).

*Note:* Config files must be regular JSON objects $\le 64\text{ KiB}$ and must **not** be group- or world-writable.

### Environment-Only Settings
The following switches are strictly environment-based and cannot be placed in JSON config files to prevent accidental global disabling:
*   `VALIDATION_GATE_CONFIG`
*   `CLAUDE_CONFIG_DIR`
*   `COMPLETION_GATE_SKIP_HEADLESS`
*   `VALIDATION_GATE_IN_JUDGE`
*   `VALIDATION_GATE_JUDGE_NONCE`

### Core Configuration Parameters

| Parameter | Default | Purpose |
| :--- | :--- | :--- |
| `VALIDATION_GATE_JUDGE` | `auto` | Judge backend selection (`auto`, `ollama`, `claude-cli`, `anthropic`, `openai-compatible`). |
| `VALIDATION_GATE_ALLOW_METERED` | `0` | Set to `1` to allow `auto` mode to fall back to metered cloud APIs. |
| `OLLAMA_URL` | `http://localhost:11434/api/generate` | Ollama API generation endpoint. |
| `OLLAMA_VERIFIER_MODEL` | `llama3.2:3b` | Default Ollama model (`gemma4:26b` recommended for production). |
| `OLLAMA_VERIFIER_TIMEOUT_S` | `60` | Per-call verifier timeout in seconds (clamped to 90s budget). |
| `COMPLETION_GATE_FAIL_CLOSED` | `1` | Controls whether verifier outages block claims (`1`) or pass (`0`). |
| `SUBAGENT_GATE_FAIL_CLOSED` | `0` | Controls subagent outage handling (`0` passes, `1` blocks). |
| `SUBAGENT_GATE_DISABLED` | *(unset)* | Set to `1` as a total kill switch for subagent verification. |
| `SUBAGENT_GATE_SKIP_TYPES` | *(unset)* | Comma-separated list of `agent_type` names to skip. |
| `GEMINI_VERIFIER_CONFIRM` | `0` | Set to `1` to enable cloud second-opinion verification on local FAIL verdicts. |
| `VALIDATION_GATE_NOTIFY` | *(unset)* | Command path executed on FAIL verdicts or verifier outages. |

### Audit Logging & State Files
Verdicts and logs are stored under `VALIDATION_GATE_STATE_DIR` (default `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate`):
*   **Directory Permissions:** Created as `0700`.
*   **File Permissions:** Written as `0600`.
*   **Main Verdicts:** `<state_dir>/completion/<timestamp>_<session_prefix>.json`
*   **Subagent Verdicts:** `<state_dir>/subagent/<timestamp>_<agent_type>_<agent_prefix>.json`
*   **Log Files:** `<state_dir>/completion_gate.log` and `<state_dir>/subagent_gate.log`

---

## Usage, Tuning & Judge Backends

### Backend Options (`VALIDATION_GATE_JUDGE`)

| Backend Mode | Description | Cost Model | Privacy / Data Target |
| :--- | :--- | :--- | :--- |
| `ollama` | Local Ollama instance via `OLLAMA_URL`. | Free | Stays local (`http://localhost:11434`). |
| `claude-cli` | Runs `claude -p --model haiku` in an isolated temp directory. | Subscription usage | Sent to Anthropic via login. |
| `anthropic` | Anthropic Messages API (`claude-haiku-5-5`). | **Metered** (API key) | Sent to Anthropic API. |
| `openai-compatible` | Any `/chat/completions` endpoint (OpenAI, Gemini, OpenRouter, vLLM). | **Metered** (Hosted) | Sent to configured base URL. |
| `auto` (Default) | Tries Ollama $\rightarrow$ `claude-cli` $\rightarrow$ Metered APIs (if `ALLOW_METERED=1`). | Free unless opted-in | Depends on active backend found. |

### Model Selection & Hardware Guidance
*   `llama3.2:3b` (Default): Requires $\sim 2\text{ GB}$ VRAM/RAM. Fast ($<4\text{ s}$ latency), but prone to false-positive FAIL verdicts and unparseable output preambles.
*   `gemma4:26b` (Recommended): Requires $\sim 17\text{ GB}$ disk space and $\sim 20\text{ GB}+$ VRAM/RAM (e.g., $24\text{ GB}+$ GPU or $32\text{ GB}+$ Apple Unified Memory). Provides significantly superior adversarial reasoning.
*   *Latency Warning:* If a model takes longer than `OLLAMA_VERIFIER_TIMEOUT_S` ($60\text{ s}$ default), the gate times out and blocks claims under fail-closed mode.

---

## What is New in Version 0.3.12

Released on 2026-11-14 (merged via Pull Request #3), version 0.3.12 addresses rows 17, 18, and 19 from the 2026-11-13 Low-findings security triage:

### 1. Robust Confirmer Parsing (Row 17 Fix)
*   **Previous Behavior:** When cloud confirmation was enabled (`GEMINI_VERIFIER_CONFIRM=1`), the confirmer extracted the last `{...}` JSON fragment anywhere in the model output. An adversarial payload or quoted string containing JSON could overturn a local FAIL verdict.
*   **Updated Behavior:** The confirmer output is now parsed strictly using `parse_verdict_text` (the primary judge parser). If a confirmer reply wraps its verdict in prose or banner lines without matching clean verdict JSON, it is logged as an error and the local FAIL stands.
*   **Stated Limit:** The transcript excerpt remains an argument to the `agy` process call and is visible in local process listings while running.

### 2. Sanitization of `agent_type` Payload Input (Row 18 Fix)
*   **Previous Behavior:** Raw `agent_type` values provided in hook payloads were written directly into verdict filenames, log entries, and judge prompts outside nonce fences.
*   **Updated Behavior:** `subagent_completion_gate.py` now reduces `agent_type` (after `SUBAGENT_GATE_SKIP_TYPES` check) to characters matching `[A-Za-z0-9:_.-]` and caps the length at 64 characters. Disallowed characters are converted to underscores (`_`).

### 3. Explicit Pass-Through Logging for Disabled Switches (Row 19 Fix)
*   **Previous Behavior:** When environment bypass switches (`COMPLETION_GATE_SKIP_HEADLESS=1`, `SUBAGENT_GATE_DISABLED=1`, or skip-list matches) bypassed verification, no log line was recorded.
*   **Updated Behavior:** Both gates now write an explicit pass-through log line (e.g., `<SWITCH>=1 ... not judged`) before returning `{}`.

### 4. Test Suite Enhancements
Added test cases in `tests/test_no_weakening.py` (W-11b for confirmer shapes, W-13b for gate switch pairs) and `tests/test_config.py` (C-18 for agent_type reduction).

---

## Key Themes Analysis

```
                    +------------------------------------+
                    |        Claude Code Hook Payload    |
                    +------------------------------------+
                                      |
                                      v
                    +------------------------------------+
                    |   Regex Completion Pre-Filter      |
                    | (done, fixed, resolved, etc.)      |
                    +------------------------------------+
                               /              \
                    No Match  /                \ Match Found
                             v                  v
                   +------------------+   +---------------------------------+
                   | Return {}        |   | Check Recursion & Judge Locks   |
                   | (Fast Pass-Through) | +---------------------------------+
                   +------------------+                 |
                                                        v
                                          +---------------------------------+
                                          | Execute Adversarial Judge Model  |
                                          | (Ollama, claude-cli, API, etc.) |
                                          +---------------------------------+
                                                        |
                                       +----------------+----------------+
                                       |                                 |
                                       v                                 v
                            +--------------------+            +--------------------+
                            |    VERDICT: PASS   |            |    VERDICT: FAIL   |
                            +--------------------+            +--------------------+
                                       |                                 |
                                       v                                 v
                            +--------------------+            +--------------------+
                            | Return {}          |            | Return Block       |
                            | (Turn Allowed)     |            | {"decision":"block"|
                            +--------------------+            +--------------------+
```

### Theme 1: Evidence-Based AI Accountability
AI models tend to communicate completion aggressively. `bulletproof-validation-gate` shifts the burden of proof back to the assistant. Claims must be supported by concrete evidence (logs, command output, test execution) or explicitly marked as pending verification.

### Theme 2: Fail-Closed System Reliability
Silent hook failures can compromise safety. The main gate defaults to fail-closed (`COMPLETION_GATE_FAIL_CLOSED=1`), ensuring that judge outages, network failures, or malformed responses do not result in unverified claims slipping past audit controls.

### Theme 3: Zero-Trust Isolation and Data Protection
From strict URL userinfo redaction and redirect refusal to process isolation for `claude-cli` judges, the gate assumes that input payload text is untrusted. Inputs are sanitized, fenced with nonces, and scrubbed of sensitive information before entering logs or judge prompts.

---

## Important Quotes with Context

### Quote 1: On Core Purpose
> *"AI coding assistants love to say 'Done!', 'Fixed!', 'All working!' — often without actually showing you the evidence. bulletproof-validation-gate is a Claude Code plugin with two hooks that intercept those claims and route them to a judge model... whose only job is to **disprove** them."*
*   **Context:** README overview explaining why simple completion confirmations are inadequate for quality control.

### Quote 2: On The PASS Contract
> *"A claim PASSES only if it has a concrete subject, cites observable evidence (file paths, command output, URLs, timestamps, test results) that matches the claim — or it explicitly marks itself 'pending verification'."*
*   **Context:** `HOW-TO-USE.md` defining the verifier's strict criteria for accepting a completion message.

### Quote 3: On Zero-Dependency Design
> *"bulletproof-validation-gate has no third-party dependencies. The tool is three scripts... that import only the Python standard library. This is by design: the gates must run reliably inside Claude Code hooks with no pip install step, no virtualenv, and nothing that could drift or break a user's session."*
*   **Context:** `SBOM.md` detailing the architectural decision to maintain a zero-dependency posture.

### Quote 4: On Fail-Closed Philosophy
> *"An unverified claim is not a verified one. If the verifier cannot answer, the main gate blocks once and says the problem is availability, not judgement; you can switch it to fail open."*
*   **Context:** `OVERVIEW.md` explaining the rationale behind blocking claims during verifier outages.

---

## Actionable Insights & Guidance

### Operational Checklist for Administrators
1.  **Verify Ollama & Model Status:** Ensure Ollama is running (`ollama serve`) and the recommended model is pulled (`ollama pull gemma4:26b`).
2.  **Hook Timeout Alignment:** Confirm that Claude Code hook registration timeouts are set to $\ge 90\text{ s}$ for `Stop` and $\ge 330\text{ s}$ for `SubagentStop`.
3.  **Config Permissions Audit:** Verify that `validation-gate.json` or `config.json` files are created with permissions `0600` or `0644` and are strictly **not** group- or world-writable.
4.  **Backend Pinning for Hardened Environments:** When running hooks under `env -i` launchers, explicitly set `VALIDATION_GATE_JUDGE` in `validation-gate.json` next to the gate scripts to prevent PATH lookup failures.
5.  **Run Built-In Validation Tests:** Execute `bash tests/test_gate.sh` to confirm proper hook execution (`smoke_hooks: 9/9 passed`).

### Assistant Prompting Guidance for Operators
To prevent valid work from being blocked by the gate, instruct assistants to structure completion turns around verifiable artifacts:

```
[BAD / BLOCKED]:
"Fixed the login bug and verified the implementation works."

[GOOD / PASSED]:
"Fixed the login redirect in auth.py. Verified by executing:
pytest -q tests/test_auth.py -> 3 passed in 0.12s.
Inspected HTTP response via curl -sI http://localhost:3000/login returning 200 OK."
```