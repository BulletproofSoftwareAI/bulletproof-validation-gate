# Software Bill of Materials (SBOM)

This document is the human-readable summary of the machine-readable CycloneDX SBOM at
[`bulletproof-validation-gate.cyclonedx.json`](bulletproof-validation-gate.cyclonedx.json)
(CycloneDX 1.5).

## Summary

| Metric | Value |
|--------|-------|
| Distributable components (third-party) | **0** |
| Third-party runtime dependencies | **0** |
| Third-party dev/test dependencies | **0** |
| Dependency manifests present | none (`requirements.txt`, `pyproject.toml`, `setup.py`, lockfiles are all absent) |
| Language / runtime | Python (CPython) ≥ 3.9 |
| Container base images | none (no `Dockerfile`, no compose stack) |
| License | Apache-2.0 |

**`bulletproof-validation-gate` has no third-party dependencies.** The tool is four
scripts — `completion_claim_gate.py`, `subagent_completion_gate.py`, `intent_judge.py` and
`stop_chain.py` — plus the vendored first-party bulletproof-core in `vendor/` (see "Vendored first-party
code" below), all importing only the Python **standard library**. This is by design: the
gates must run reliably inside Claude Code hooks with no `pip install` step, no
virtualenv, and nothing that could drift or break a user's session. The only entry in the
CycloneDX `components` array is that first-party vendored code; the standard library
ships with the CPython interpreter and is not a separately-distributed package.

## Standard-library modules used

These are part of CPython and are **not** external dependencies — they are listed for
transparency about the tool's surface area:

| Module | Purpose in the gate |
|--------|---------------------|
| `json` | Parse the hook payload and the config file; build the response; parse the verdict |
| `os`, `stat`, `errno` | Environment settings; private (0600/0700) verdict and log writes; config-file and lock-file checks |
| `re` | Match completion-language patterns; strip `<think>` tags and code fences from model output |
| `secrets` | Per-call random fences around the judged text in the verifier prompt |
| `subprocess` | Run the optional notifier, the optional cloud confirmer (both off by default) and the `claude` CLI judge backend |
| `fcntl`, `contextlib` | The shared judge lock (`flock`) that serialises verifier calls |
| `signal`, `time` | The hook-budget backstop (`SIGALRM`), deadlines and latency |
| `socket`, `urllib.request`, `urllib.error`, `urllib.parse` | POST the claim to the judge endpoint (Ollama `/api/generate`, the Anthropic Messages API or an OpenAI-compatible `/chat/completions`); classify timeouts; percent-decode a URL's userinfo for redaction |
| `unicodedata` | NFKC-normalize a judge URL before it is split for redaction and for the credential refusal (the form urllib judges) |
| `shutil`, `tempfile` | Find the `claude` CLI on `PATH`; run it from an empty temporary directory |
| `hashlib`, `ctypes`, `struct` | The machine-JSON skip: message hash, and macOS process-ancestry checks |
| `argparse`, `glob` | `intent_judge.py` command line; find session transcripts to replay |
| `sys` | Read stdin, write the hook response, exit |
| `pwd` | Fill a missing `USER` / `LOGNAME` for the `claude` CLI judge from the password database |
| `datetime`, `pathlib` | UTC timestamps; resolve and create the verdict/log directories |
| `__future__` | `annotations` (postponed evaluation of type hints, so the 3.9 floor holds) |

## Vendored first-party code

The main gate's done-check logic (completion-language pre-filter, claim tiers, the
deterministic evidence check, the judge prompt and verdict parser, the refusal texts and
the transcript turn reader) is **bulletproof-core**, the same organisation's
framework-neutral decision core (Apache-2.0), vendored unchanged under `vendor/`. It is
first-party code, not a third-party dependency, and like the gates it imports only the
standard library (`__future__`, `copy`, `enum`, `importlib`, `inspect`, `json`, `os`,
`re`, `secrets`, `stat`, `typing`). `vendor/VENDORED.json` records the source commit and every
vendored file's SHA-256; `tests/test_vendored_core.py` fails if a file differs from that
record, and `tools/update_vendored_core.py --core <checkout>` is how the copy is
refreshed. It appears in the CycloneDX file as a `library` component.

Two optional sibling modules are not part of this package: `emit` and `gates`, imported in a
`try` from a hardened install's `_vendor/harness/` directory. A plain plugin install ships no
`_vendor` directory, so both imports fail and their features are off.

## External runtime requirement (not a Python package)

The gate needs one judge backend (`VALIDATION_GATE_JUDGE`, default `auto`): a local
**Ollama** endpoint (default `http://localhost:11434/api/generate`, model `llama3.2:3b`),
the **Claude Code CLI** (`claude`) logged in with a Claude subscription, or, on explicit
opt-in, the Anthropic Messages API or an OpenAI-compatible endpoint. All of them are
installed and run by the operator **outside** this repository: they are network services
or a separate CLI, not Python dependencies, and so do not appear in the SBOM as
components. None is required: with no backend under `auto` the main gate runs its
deterministic evidence check alone. If a configured backend does not answer, the main gate
fails **closed** and the subagent gate fails **open** by default; see [ADMINISTRATOR.md](ADMINISTRATOR.md#when-the-verifier-is-down).

## Test / CI tooling

The test suite (`tests/`) uses only the standard library (`unittest`, a raw-socket fake
Ollama, fake Anthropic / OpenAI-compatible servers, a fake `claude` CLI, fake
confirmer/notifier fixtures); `tests/test_gate.sh` wraps the stdlib smoke
test `tests/smoke_hooks.py`. CI installs no PyPI package.

## Regenerating this SBOM

Because there are no manifests to resolve, the SBOM is maintained by hand and verified by
inspecting the imports:

```bash
grep -nE '^\s*(import|from)\s' completion_claim_gate.py subagent_completion_gate.py intent_judge.py stop_chain.py
# Every module listed must be a Python standard-library module, except the optional
# _vendor/harness/ modules emit and gates and the vendored bulletproof_core (see above).
python3 -m unittest tests.test_vendored_core   # vendored files match VENDORED.json
```

If a third-party dependency is ever added, install it and regenerate a real CycloneDX
document (e.g. with `cyclonedx-py` or `syft`) and replace the hand-maintained file.

---

Apache-2.0 © 2026 bulletproofsoftware-ai. See [LICENSE](../LICENSE) and [NOTICE](../NOTICE).
