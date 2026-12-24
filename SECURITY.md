# Security Policy

This document describes how to report security vulnerabilities in the **bulletproof-validation-gate** project and the response commitments of the maintainers.

## Supported Versions

| Version Range | Supported |
|---------------|-----------|
| `0.5.x` (current) | Yes — receives security fixes |
| `0.4.x` | Security fixes until 2027-03-19 (90 days after 0.5.0) |
| `0.3.x` | Security fixes until 2027-03-07 (90 days after 0.4.0) |
| `0.2.x` | Security fixes until 2027-01-27 (90 days after 0.3.0) |
| `0.1.x` (initial release line) | Security fixes until 2027-01-27 (90 days after 0.2.0) |
| Any pre-release / branch builds | No — use only for testing |

When a new minor or major release ships, the previous minor remains supported for 90 days for security fixes only.

## Reporting a Vulnerability

**Please do NOT open a public GitHub issue for security vulnerabilities.** Public disclosure before a fix is available puts users at risk.

Report vulnerabilities privately via
[GitHub Security Advisories](https://github.com/BulletproofSoftwareAI/bulletproof-validation-gate/security/advisories/new)
("Report a vulnerability" on the repository's Security tab).

Include the following in your report:

1. **Affected component** — e.g. the transcript reader, the completion-pattern matcher, the Ollama call, the config-file loader, the judge lock, the verdict logger, the notifier or confirmer call in `completion_claim_gate.py` / `subagent_completion_gate.py`, or `stop_chain.py`
2. **Vulnerability class** — e.g. prompt injection, command injection, information disclosure, path traversal, denial of service
3. **Impact** — what an adversary can achieve
4. **Reproduction steps** — a minimal proof of concept
5. **Affected version(s)** — git SHA or release tag
6. **Suggested mitigation** (optional)
7. **Your contact details** — you may report anonymously, but we cannot then acknowledge or credit the report

### Response Targets

| Stage | Target |
|-------|--------|
| Acknowledge receipt | 3 business days |
| Initial severity assessment | 7 business days |
| Fix or documented mitigation for High/Critical | 30 days |
| Public advisory after fix ships | 7 days |

We ask that you allow 90 days before public disclosure, or until a fix ships, whichever comes first.

## Security Model

This is a pair of **Claude Code hooks** (`Stop` and `SubagentStop`). It runs on your machine, with your user's privileges, on every turn end. Understanding what it does and does not defend against matters more than usual, because it sits in the trust path of an assistant that is itself editing your code.

### What it is, and what it is not

The gate is an **advisory quality control, not a security boundary.** It exists to stop an assistant from claiming "done" without evidence. It does not sandbox the assistant, does not restrict what the assistant may do, and must not be relied on to prevent malicious action. An assistant that wants to bypass it can simply avoid completion language.

### Trust boundaries

- **Assistant transcript (input)** — the gate reads the assistant's final message and sends it, with a transcript excerpt, to the judge backend (see **Judge backend** below; with the default `auto` that is a local Ollama model when one answers, otherwise your `claude` CLI login). That text is **untrusted**: it may contain content the assistant copied from a web page, a dependency, or a repository file. A crafted transcript can attempt to steer the verifier's verdict (prompt injection against the judge). The judged text is fenced with per-call random markers and declared as data, which stops forged delimiters but not every steering attempt. The consequence is bounded — the worst outcome is a wrong PASS/FAIL on a completion claim — but do not extend this component to take actions based on verifier output without re-reading this note.
- **Long messages** — a final message over about 8,000 characters is not sent whole. The judge gets its head, its tail and the text around each piece of completion language, with a marker `[... N characters omitted by the gate ...]` where text was left out, so a claim placed at the end of a long message is judged. Evidence that sits only in an omitted stretch is not seen; the transcript excerpt (last ~3,000 characters, each entry cut to its head and tail) is the judge's other source.
- **Judge-session marker** — the recursion guard that survives `env -i` trusts a `vg-judge-*` directory only when its marker names a process that is both an ancestor of the hook and a running gate (checked on that process's command line), and, when the starting gate's nonce reaches the hook's environment, only when the nonces match. A marker the judged session writes itself, naming its own parent, is not trusted. Where ancestry or command lines cannot be read the marker is ignored and the claim is judged. The environment switch `VALIDATION_GATE_IN_JUDGE=1` remains privileged configuration: whoever can set the hook's environment can turn the gate off.
- **Config file (privileged configuration)** — settings can come from a JSON file (`$VALIDATION_GATE_CONFIG`, then `validation-gate.json` next to the gates, then `~/.claude/validation-gate/config.json`). The gate refuses a file that is group- or world-writable, a symlink, or not a regular file, but whoever can write the file can switch the gate off or point it elsewhere: protect it like `settings.json`. In hardened installs keep it root-owned next to the gates, where it takes precedence over the user's file. Settings that file lists under `"locked"` (for example `COMPLETION_GATE_FAIL_CLOSED`, `VALIDATION_GATE_JUDGE`, `VALIDATION_GATE_NOTIFY`) also take precedence over the environment, so a `settings.json` `env` block cannot turn fail-closed off or point the notifier at another program; a `"locked"` list in any other file is ignored.
- **`VALIDATION_GATE_NOTIFY` (privileged configuration)** — if set, this names an executable that the gate runs on failure. It is invoked via `subprocess.run` with an argv **list** and `shell=False`, so the subject and body are passed as literal arguments and cannot be reinterpreted as shell commands (`fire_notify` in `completion_claim_gate.py`). It is **off** unless set. The path itself is operator-supplied and carries the same trust level as your `settings.json`. Anyone who can set it can make the gate execute a program of their choosing — treat it as equivalent to write access to your shell profile.
- **Cloud confirmer (`GEMINI_VERIFIER_CONFIRM`, `GEMINI_VERIFIER_CMD`)** — **off** by default. When enabled, claims the local verifier FAILed are sent to the named CLI (default `agy`) and therefore to its cloud provider. The Gemini API-key variable is stripped from the child environment so the CLI cannot fall back to a metered key. `GEMINI_VERIFIER_CMD` is privileged configuration like the notifier.
- **Judge backend (`VALIDATION_GATE_JUDGE`)** — decides where the judged claim and transcript excerpt are sent. The default is `auto`, and **`auto` does not guarantee that data stays on your machine**: it uses Ollama at `OLLAMA_URL` when that answers with the model; otherwise, if the `claude` CLI is installed and logged in with a Claude subscription, it runs `claude -p`, which sends the claim and excerpt to Anthropic under your own account. Only with `VALIDATION_GATE_ALLOW_METERED=1` and a key variable set does `auto` go on to the Anthropic API (`VALIDATION_GATE_ANTHROPIC_URL`, default `https://api.anthropic.com/v1/messages`) or an OpenAI-compatible endpoint (`VALIDATION_GATE_OPENAI_BASE_URL`, default `https://api.openai.com/v1`). To keep every judged claim on your machine, set `VALIDATION_GATE_JUDGE=ollama` with a local `OLLAMA_URL`.
- **Ollama endpoint (`OLLAMA_URL`)** — defaults to `http://localhost:11434/api/generate`. With the Ollama backend the transcript excerpt is sent here. If you repoint this at a remote host, **your assistant transcripts leave your machine**, including whatever source code or secrets happen to appear in them.

### Failure behaviour

Since 0.2.0 the main gate **fails closed by default**: when the verifier is unreachable, times out, or returns no usable verdict (anything other than one JSON object whose `verdict` is `PASS` or `FAIL`), the claim is blocked once with a message stating that the verifier is unavailable (`FAIL_CLOSED_ON_VERIFIER_ERROR` in `completion_claim_gate.py`). An unanswered verification is not evidence that a claim is sound, and the block is bounded to one per turn chain (the gate recognises its own "could not verify" block on the continuation and lets it through), so the session is not wedged. Set `COMPLETION_GATE_FAIL_CLOSED=0` (or the 0.1.x name `VALIDATION_GATE_STRICT=0`) to let unverified claims through; the outage is still logged and, if a notifier is configured, notified with a body that states what the gate actually did. The subagent gate **fails open by default** (`SUBAGENT_GATE_FAIL_CLOSED=1` to block), so delegated work is never wedged by a down verifier. A SIGALRM backstop answers before the hook's registered timeout, because a hook killed at its timeout emits nothing and Claude Code treats that as a pass.

### Data at rest

- Verdicts are written under `VALIDATION_GATE_STATE_DIR` (default `~/.claude/validation-gate/`, subdirectories `completion/` and `subagent/`) with logs beside them. Directories are created 0700 and files 0600. **Verdicts contain excerpts of assistant output**, which can include file paths, code, command output, and anything else that appeared in the turn. They inherit the sensitivity of the work you do with Claude Code. Include them in your retention and deletion policy; nothing in this project prunes them for you.

### Not in scope

- The gate does not authenticate the Ollama endpoint or verify the identity of the verifier model.
- The gate does not protect against an assistant that avoids completion language, rephrases around the patterns in `COMPLETION_PATTERNS`, or simply stops mid-task.
- Verifier verdicts are model output and are **not** guaranteed correct in either direction. A PASS is not an assurance that work was actually completed.

## Security Practices in This Repository

- The project is pure standard-library Python; it adds no third-party runtime dependencies, so there is no dependency supply chain to compromise.
- The notifier and confirmer subprocesses are invoked with an argv list and never `shell=True`; both are off by default, and `tests/test_privacy_defaults.py` proves that, with defaults and an Ollama that answers with the model, no process is started and no host other than the configured Ollama is contacted. Without such an Ollama, the default `auto` judge starts `claude` (see **Judge backend** above).
- No credentials, private hostnames, or environment-specific endpoints are committed; every setting is an environment variable or config-file key. No setting sends data to a third party unless `auto` falls back to your logged-in `claude` CLI, or you opt in (a cloud judge backend, `VALIDATION_GATE_ALLOW_METERED=1`, the confirmer, or a remote `OLLAMA_URL`).
- GitHub Actions are pinned to full commit SHAs.
- CodeQL runs on push, pull request, and a weekly schedule.
