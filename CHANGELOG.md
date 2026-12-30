# Changelog

All notable changes to this project are documented here. Versions follow
[Semantic Versioning](https://semver.org/); the single version source is
`.claude-plugin/plugin.json` (the marketplace entry and the SBOM carry the same number,
and `tests/test_hook_registration.py` fails if they disagree).

## Unreleased

### Changed

- **New overview picture, briefing and slide deck.** They describe 0.5.0 (before: 0.3.12). The video is still the one for 0.3.12.

### Added
- **The done-check's decision logic is bulletproof-core's, vendored.** The completion-language
  pre-filter, the claim tiers, the deterministic evidence check, the judge prompt and verdict
  parser, the refusal texts and the transcript turn reader now come from bulletproof-core's
  `done_check` policy, copied unchanged into `vendor/bulletproof_core/` (commit and per-file
  SHA-256 in `vendor/VENDORED.json`; `tools/update_vendored_core.py` refreshes it). The gate
  keeps its names as re-exports, its judge backends, its config and its packaging. Behaviour is
  unchanged: the 43-case golden corpus in bulletproof-core
  (`tests/golden/claude_code/done_check`, recorded from this gate at e72c02c) replays
  byte-identical against this gate. A gate whose `vendor/` is missing or broken refuses every
  done-claim with an install-problem message instead of letting it through. Install: keep
  `vendor/` next to the gates (`install.sh` checks for it).

### Security
- **No code outside `vendor/` runs through a symlink.** Before the vendored core executes,
  every path in `vendor/bulletproof_core/` (the package, its directories and files), and
  `vendor/` itself, must resolve inside `vendor/`. A symlink pointing elsewhere refuses every
  done-claim with the install-problem message; before this, the after-import origin check
  caught it only once that code had already run (#22).

### Fixed
- **The judge sees the head and tail of a transcript entry larger than 8 MiB.** The main gate's
  excerpt used to drop such an entry. An entry that starts more than 64 MiB before the last
  8 MiB of the transcript keeps its tail only. This comes with the refreshed bulletproof-core
  copy in `vendor/` (#22).
- **A failed refresh of the vendored core leaves the previous copy in place.**
  `tools/update_vendored_core.py` now builds and verifies the complete file set and
  `vendor/VENDORED.json` beside `vendor/`, then swaps the directory. A failure while copying,
  verifying or swapping keeps the previous copy (#22).

## 0.5.0 — 2026-12-19

### Added
- **Deterministic evidence check in the main gate, always on.** Before any judge, a final
  message that states the work is done must come with observable evidence in the same
  turn: a command run together with its output, a test result line, a URL with an HTTP
  status, or a file:line. All of it must come from a tool run in the turn: a file:line
  counts when it is in tool output, or when the message cites it and the turn read that
  file; a command that only echoes text (`echo`, `printf`, `true`) is not evidence. "The tests pass" needs a test result line;
  "deployed" or "live" needs a URL with a status or a command with its output. Without it
  the turn is refused with `COMPLETION-CLAIM GATE refused this turn's done-claim: evidence
  is missing.` and two plain sentences naming what is missing and what would satisfy it.
  The newest test run decides: one that shows failures, or ran no tests, does not prove
  the tests pass. A plain statement that
  the work is done ("Done.", "Task complete.", "I fixed the parser", "all tests pass") is
  refused without evidence whatever a judge says; completion wording that may not be a
  claim about this turn ("Phase 1 was completed by the previous team") goes to the judge
  as before, and is refused without evidence only when there is no judge. Negated, hedged,
  conditional and question forms, code, and a word that merely appears ("a fixed-size
  queue") are not claims. The turn is everything after the last message the user typed
  (Stop-hook feedback, tool results and other injected entries are not boundaries). Every
  scan is line- or window-based, linear in the text, and capped (64 KB of the final
  message, 64 KB per tool result, 2 MB of tool output in all, newest first). No model, no
  network, standard library only.
- A message that only says the tests pass ("All tests pass.") is now completion language
  for the pre-filter, so it is checked (and judged) like any other done-claim.
- **Zero-sibling CI job** (`tests/zero_sibling.py`): the plugin alone on a clean Linux
  runner, with no Ollama, no `claude` CLI, no other Bulletproof tool, no `_vendor/`
  modules and no config, runs every registered hook through `sh -c` as Claude Code does
  and must refuse an unevidenced done-claim by naming the missing evidence.

### Changed
- **No judge at all is deterministic-only, not an outage.** Under `auto`, when no Ollama
  answers with the model and no `claude` CLI is logged in with a subscription (and no
  metered API is opted in), the main gate no longer blocks every done-claim with "could
  not verify ... Configure a judge backend". The evidence check decides, and each such
  `Stop` logs one line, `deeper check off: <why each judge was skipped>; ... To turn the
  judge on, start Ollama ... or ... claude auth login`. That line is never the refusal
  reason. The verdict file records `"judge": "off"`. A pinned judge, or one that is found
  but then fails, is still an outage and fails closed as before. The judge order is
  unchanged: Ollama, then the `claude` CLI on a subscription, then (opt-in only) a metered
  API, then deterministic-only.
- **A judge adds to the evidence check and never replaces it.** For a plain statement that
  the work is done, the stricter result always wins: a judge PASS cannot let it through
  without evidence, and a judge FAIL still blocks a claim that has evidence. When the
  check refuses, the judge is not asked (nothing is sent off the machine). Looser
  completion wording, which the check cannot tell from a non-claim, is the one case the
  judge decides alone, as it did before this check existed; with no judge it is refused.
- Verdict files and the telemetry event carry the check's result (`evidence`,
  `evidence_check`). The subagent gate and the intent judge are unchanged.

### Fixed
- **One log call is always one line in the gate logs.** Both gates wrote each message raw,
  so a judge's reason holding a line break could add a line of its own to the log, such
  as a fake `Verifier unavailable — failing CLOSED (session=<id>)`. Line breaks (`\r`,
  `\n` and every other character Python splits lines on) are now written as visible
  escapes (`\r`, `\n`, `\x0b`, ...), in both log writers of the main and subagent gates.

### Other
- CI skips builds and tests for pull requests that change only docs or media; the README
  infographic is regenerated.

## 0.4.0 — 2026-12-07

### Added
- **Intent judge, log-only preview (`intent_judge.py`).** It judges what a final message
  tells the user, and whether the turn's real tool results support it, instead of
  matching completion keywords. Code assembles the record: every call of the turn, the
  failed calls, and evidence found by searching the session (tool calls with their
  recorded results, the compaction summary, the request) for the message's own terms.
  One judge call labels each claim supported, contradicted, unsupported or hedged
  against that record. (A two-pass design, with claims first and then evidence per
  claim, was built and measured on real transcripts; with a local model it blocked
  about four times as often, so it was dropped.) A pure
  function maps them to block, note or pass per level (`light`, `standard`, `strict`,
  `auto`). An admin-file-only `VALIDATION_GATE_LEVEL_FLOOR` stops a level from being
  lowered. It is registered as a second `Stop` hook, off unless
  `VALIDATION_GATE_INTENT=shadow`, and even then it only logs, from a detached process:
  it never blocks a turn. `replay` measures it on existing transcripts, `replay
  --refused` judges the messages a live gate refused (the catch test), and `report`
  summarises the log. The main gate and the subagent gate are unchanged.
- **`VALIDATION_GATE_MAIN`: a mode for the main gate** (`on`, `shadow`, `off`), so it can
  run beside another completion gate without judging or blocking the same turn twice.
  Until now only the subagent gate had a switch (`SUBAGENT_GATE_DISABLED`). `on` (the
  default) is the behaviour so far. `shadow` judges, logs and records each claim as under
  `on`, but never blocks: every block it would have made, the hook-budget backstop's
  included, is logged as `shadow: would block — <first line>`, the hook prints `{}`, and
  the notifier is not run (`shadow: notifier not run (<subject>)`). `off` passes every
  `Stop` at once with one log line, `pass-through: VALIDATION_GATE_MAIN=off`. Any other
  value runs as `on` and is logged. An environment variable or a config-file key, like
  the other settings; the subagent gate does not read it.
- **Locked settings in the administrator's config file.** `validation-gate.json` next to
  the gates may list setting names under `"locked"`; each takes the admin file's value,
  or its default when the file gives none, over the environment and over any other
  config file, in both gates. Before, a `settings.json` `env` block could set
  `COMPLETION_GATE_FAIL_CLOSED=0`, switch the confirmer on, or point
  `VALIDATION_GATE_NOTIFY` at another program, whatever the admin file said. Locking
  `COMPLETION_GATE_FAIL_CLOSED` also locks `VALIDATION_GATE_STRICT`. The admin file is read
  for its locks even when `VALIDATION_GATE_CONFIG` names another file. A `"locked"` list
  in the user's file, or in an admin file that is refused, locks nothing. Each value a
  lock overrides is logged (`admin-locked setting <name>: ... value ignored`).

### Fixed
- **A refused administrator's config file no longer changes the judge silently.** When
  `validation-gate.json` next to the gates existed but was refused (group- or
  world-writable, not a regular file, ...), the gate fell back to `auto` with one log
  line, and `auto` could pick `claude -p` and send claims off the machine although the
  administrator had pinned a local judge. Now, while that file is refused, `auto` uses
  local Ollama only, in both gates (no `claude` CLI, no API; without a usable Ollama it
  is the usual verifier ERROR), and every `Stop` the main gate judges carries a
  `systemMessage` naming the file and the reason. The subagent gate logs it.

### Changed behaviour
- With an admin file that has no `"locked"` key, nothing changes. The config loader is
  split into `_read_config_file` and `_config_values` (shared verbatim by both gates, as
  before) so that the lock reader applies the same file checks.
- While an administrator's config file is refused, the main gate's hook output on a
  judged `Stop` is `{"systemMessage": ...}` (with `decision`/`reason` when it blocks)
  instead of `{}`; a `Stop` with nothing to judge still prints `{}`.

### Tests
- `tests/test_config.py`: C-19 (`off`, from the environment and the config file; the
  subagent gate still judges), C-20 (`shadow` on a FAIL and on a fail-closed verifier
  ERROR: no decision, no notifier; control under `on`), C-21 (`shadow` and the backstop),
  C-22 (an unknown value runs as `on`). `tests/test_static_contract.py` lists the new
  setting.
- `tests/test_config.py`: C-23 (a lock beats the environment and a
  `VALIDATION_GATE_CONFIG` file; control without the lock), C-24 (a lock with no value
  takes the default and `VALIDATION_GATE_STRICT` cannot undo it; a `"locked"` list in
  the user's file or in a refused admin file locks nothing), C-25 (locked notifier,
  confirmer, main-gate mode and subagent kill switch). S-10 now also compares the new
  loader helpers and `CONFIG_LOCK_ALIASES` across the two gates.
- `tests/test_judge_backends.py`: J-19b (a refused admin file: `auto` consults neither
  the claude CLI nor an opted-in API in either gate, the main gate's output carries the
  notice; control without the file picks the claude CLI), J-19c (an admin path that is
  a directory, with `VALIDATION_GATE_CONFIG` naming a valid user file: judged by local
  Ollama with the notice; a `Stop` with nothing to judge prints `{}`).

## 0.3.12 — 2026-11-14

Fixes for rows 17, 18 and 19 of the 2026-11-13 Low-findings triage. One pull request: #3.

### Fixed
- **Low-findings fixes, 2026-11-13 triage rows 17, 18 and 19 (#3).** Row 17: the opt-in
  confirmer (`GEMINI_VERIFIER_CONFIRM=1`) took the last `{...}` fragment anywhere in its
  output, so a JSON object the model quoted from the claim after its real verdict could
  overturn a local FAIL. The confirmer's reply now goes through `parse_verdict_text`, the
  primary judge's parser. Row 18: `agent_type` from the hook payload was used as written
  in the verdict file name, in the judge prompt outside the nonce fences, and in log
  lines. `subagent_completion_gate.py` now reduces it, after the skip-list check, to
  `[A-Za-z0-9:_.-]`, at most 64 characters. Row 19: two environment switches and the
  sub-agent kill switch passed a claim through with no log line. Both gates now write a
  `pass-through: <SWITCH>=1 ... not judged` line before passing through. Not in this
  release: row 17 also asked for the confirmer prompt to go on stdin instead of the
  command line; the transcript excerpt is still an argument of the `agy` process,
  readable in the process list by other local users while it runs (accepted as a stated
  limit; only with the opt-in confirmer switched on).

### Changed behaviour
- **Row 17.** With the confirmer on, a confirmer reply that wraps its verdict in other
  text (a banner line, prose around the JSON) no longer counts as a verdict: it is logged
  as an error and the local FAIL stands. Before, the last JSON object in the output was
  taken.
- **Row 18.** An agent type holding a character outside `[A-Za-z0-9:_.-]`, or longer
  than 64 characters, appears in verdict file names, the judge prompt and the log with
  those characters replaced by `_`. `SUBAGENT_GATE_SKIP_TYPES` is still matched against
  the type as sent.
- **Row 19.** One more log line per switched-off run. No decision changes.

### Tests
- `tests/test_no_weakening.py`: W-11b (two confirmer reply shapes, new modes in
  `tests/fixtures/fake_agy.py`) and W-13b (four gate and switch pairs, plus a no-switch
  control). `tests/test_config.py`: C-18 (the reduced agent type).

## 0.3.11 — 2026-11-10

Two fixes from the 2026-11-10 security review, and a CI change.

### Fixed
- **A claim after the first 8,000 characters is now judged.** Both gates sent the judge
  only `claim[:8000]`, while the prefilter matched the whole message, so a long message
  ending in "everything is fixed and verified" was judged on a prefix with no claim in
  it and passed. The judge now gets the head, the tail and a window around completion
  language (`claim_excerpt`, at most about 8,000 characters), with a marker
  `[... N characters omitted by the gate ...]` wherever text is left out. Transcript
  entries are cut the same way (`entry_excerpt`: head and tail, not the head alone).
  The judge still does not read all of a long message: text outside the head, the tail
  and the windows around completion language is left out and shown only as the marker.
- **A judge-directory marker written by the judged session no longer passes.** The
  marker's pid had to be any ancestor of the hook, and the claude process is one, so a
  session could create `<tmp>/vg-judge-x/.vg-judge-marker` naming its parent and skip
  both gates without a log line. The pid must now also be a running gate (a gate script
  on its command line, read from the kernel), unreadable ancestry or command line means
  "judge", and the marker nonce is handed to the judge in `VALIDATION_GATE_JUDGE_NONCE`
  and compared when it arrives.

### Changed behaviour
- On a platform where process ancestry or command lines cannot be read (neither macOS
  nor a Linux `/proc`), the judge-directory guard is off; only `VALIDATION_GATE_IN_JUDGE`
  stops recursion there, so an `env -i` hook launcher needs to forward it.
- A gate started through a wrapper that keeps running as its parent and does not have
  `completion_claim_gate.py` or `subagent_completion_gate.py` among its first 11
  arguments is not recognised as the starting gate.

### Tests
- J-49c now asserts the forged marker is judged; J-49e (nonce, unreadable ancestry,
  non-gate ancestor), J-49f (`_pid_is_gate`), J-70..J-72 (long claim reaches the judge in
  both gates, excerpt bounds, transcript entry tail). J-44/J-44b still prove a genuine
  judge session passes through under `env -i`.

### CI
- The CodeQL workflow first asks whether the repository is private. While it is (and the
  repository variable `CODEQL_ON_PRIVATE` is not `true`) the analysis is skipped instead
  of failing at the upload; it runs by itself once the repository is public. No shipped
  file is involved.

### Documentation
- Repository links (README, `docs/INSTALL.md`, SECURITY.md, `plugin.json` homepage and
  repository, the SBOM's vcs reference) point at the `BulletproofSoftwareAI`
  organization.

## 0.3.10 — 2026-11-06

Tests from a re-verification of 0.3.9; the code is unchanged.

### Tests
- `test_X_16_direct_any_3xx_auto`: the judge origin itself answering 300, 304, 305, 306
  or 399 makes both gates block with an `ERROR` naming the status, under `auto` with a
  logged-in claude CLI and an opted-in metered API available; nothing falls back and the
  Location gets no request. U-29c pins `_is_redirect` for 300-399 (and not 2xx, 4xx,
  5xx). They kill the re-verifier's mutants W1 (a direct answer counts only for
  301/302/303/307/308) and W4 (the lower bound is 301); under either, a direct 300 fell
  back to the claude CLI and passed.
- The marketplace pin moves to `validation-gate--v0.3.10`.

## 0.3.9 — 2026-11-06

Tests and documentation from a re-verification of 0.3.8; the code is unchanged.

### Tests
- `test_X_16_connect_any_3xx`: a proxy answering `CONNECT` with 300, 304, 305, 306 or
  399 makes both gates block with an `ERROR` naming the status, and `auto` does not fall
  back to the claude CLI. `SubagentGateAlone.test_X_16_alone_connect_any_3xx` pins the
  subagent gate's fallback reason ("returned HTTP <code> (a redirect, not followed)") for
  the same codes. U-29b covers 300, 301, 303, 304, 305, 306, 308 and 399. They kill the
  re-verifier's mutants V2 (only 301/302/303/307/308 count) and V3 (the fallback names
  only those five).

### Documentation
- README: a judge request that gets any 3xx answer (300-399) is an `ERROR`; it named
  only 301, 302, 303, 307 and 308, a subset of what the code does.
- The marketplace pin moves to `validation-gate--v0.3.9`.

## 0.3.8 — 2026-11-06

A fix from a re-verification of 0.3.7: a proxy's 3xx answer to `CONNECT` was not
treated as a redirect; upgrade.

### Fixed
- **A 3xx answer to `CONNECT` is a redirect.** For an https judge URL through
  `https_proxy`, urllib asks the proxy to `CONNECT`. A proxy that answered 302 was reported
  as "cannot reach … (OSError)", not as a redirect, so under `auto` the gate fell back to
  the claude CLI or an opted-in metered API, which judged the claim. Nothing was followed
  and nothing leaked. Now http.client's "Tunnel connection failed: 3xx" is read as a
  redirect (`_tunnel_redirect`): an `ERROR` whose reason names the status and "(a redirect,
  not followed)", in `_http_json` (the `anthropic` and `openai-compatible` judges and the
  `auto` probe) and in the Ollama call of each gate, with no `auto` fallback. The
  subagent gate's fallback names it the same way.
- Tests: X-16 `test_X_16_https_proxy_connect_redirect` covers both gates and judges
  `ollama`, `anthropic` and `auto`, with the metered API opted in and the fake claude CLI
  logged in. Neither judges, and the proxy sees only `CONNECT` lines.
  `SubagentGateAlone.test_X_16_alone_connect` covers the fallback. Both fail at 0.3.7.
  U-29b pins that only a 3xx answer to `CONNECT` counts (a 502 stays an ordinary failure).

### Documentation
- README: the redirect paragraph covers a proxy's 3xx answer to `CONNECT`.

## 0.3.7 — 2026-11-05

A fix from a re-verification of 0.3.6: under `auto`, a redirected Ollama probe let the
gate fall back to another judge; upgrade.

### Fixed
- **`auto` does not fall back after a redirected probe.** The README said a 3xx on a
  judge request is a verifier `ERROR`. Under `auto`, a 3xx on the `/api/tags` probe made
  `auto` move on to the next backend: a logged-in claude CLI, or with
  `VALIDATION_GATE_ALLOW_METERED=1` and a key, a metered API, which then judged the claim.
  Nothing was followed and nothing leaked, but the claim was judged elsewhere. Now a
  redirected probe is an `ERROR` whose reason names the redirect, as for an `OLLAMA_URL`
  with userinfo, and no other backend is chosen. (`JudgeError` carries a `redirect`
  flag; `resolve_judge` reads it through `_ollama_probe`; `ollama_has_model` keeps its
  return value.) The subagent gate's fallback, used when the main gate cannot be
  imported, sends `auto` straight to Ollama and never had this fallback.
- Tests: X-16 `test_X_16_auto_no_fallback` covers both gates, with the metered API opted
  in and a key set, and the fake claude CLI logged in. A control shows that a plain 502
  probe does fall back. The test fails at 0.3.6. `test_X_16_same_origin` pins a 302 to
  another path on the same origin: one request per gate run, and the Location's path is
  never requested (the re-verifier's surviving mutant W2). `test_X_16_cross_origin` now
  checks the redirect reason under `auto` too.

### Documentation
- README: the redirect paragraph says "to another origin or to the same one", and that
  under `auto` a 3xx on the probe is an `ERROR` with no fallback.

## 0.3.6 — 2026-11-05

A fix from a re-verification of 0.3.5: the gates followed redirects, so an API key could
reach another origin; upgrade.

### Fixed
- **Redirects are not followed.** Every judge request used urllib's default opener, which
  follows a 3xx. A judge endpoint answering 302 to another origin got the `x-api-key` /
  `Authorization: Bearer` header re-sent there, and a 302 whose `Location` held
  `user:password@` was requested in turn (through the proxy, when one is set), although
  the README said the gates never send URL credentials. Both gates now open judge requests
  with `judge_urlopen`, an opener whose redirect handler follows nothing (301, 302, 303,
  307, 308). A 3xx is a verifier `ERROR` with the status and the redacted judge URL in
  the reason, never the `Location`. This covers the Ollama call of each gate, the
  `anthropic` and `openai-compatible` judges, the `auto` probe, and the subagent gate's
  fallback when the main gate cannot be imported.
- Tests: `tests/test_fail_closed_paths.py` X-16 runs a judge origin on a free 127.0.0.1
  port that answers 302 to a second 127.0.0.1 origin, recording the headers of every
  request. With both gates and judges `ollama`, `auto`, `anthropic` and
  `openai-compatible` (and the subagent gate alone), nothing reaches the second origin, and
  the key header reaches the configured origin only. A proxy answering 302 with a
  credentialed `Location` gets exactly one request per gate run, with no credentials in
  it. A unit check covers each 3xx code through `_http_json` and `ollama_has_model`. At
  0.3.5 all four X-16 tests fail. U-29 and X-15 units now also replace `judge_urlopen`,
  so their "nothing was called" check still means something.

### Documentation
- README: "The gates never send URL credentials" now reads "never send credentials
  written in a judge URL", which is what the code does; a `user:password@` in the proxy
  URL is the proxy's own login, which urllib sends to the proxy. A new paragraph says the
  gates never follow a redirect, and what that means for the key headers and for a
  credentialed `Location`.

## 0.3.5 — 2026-11-05

Fixes from a re-verification of 0.3.4: a URL password could reach a proxy, and a
percent-encoded `@` hid a password from redaction; upgrade.

### Fixed
- **A judge URL with credentials is refused; nothing is sent.** The README said a URL
  holding `user:password@` never reaches the server. With `http_proxy` or `https_proxy`
  set, urllib sent the whole URL, password included, to the proxy (in the request line,
  or in the `CONNECT` line for https). Now any judge URL (`OLLAMA_URL`,
  `VALIDATION_GATE_ANTHROPIC_URL`, `VALIDATION_GATE_OPENAI_BASE_URL`, and the `/api/tags`
  URL the `auto` probe derives) whose userinfo is not empty, as the redaction rule finds
  it after NFKC, is refused before any request is built. The result is a verifier `ERROR`
  whose reason shows the redacted URL. This holds in both gates, for every judge that
  uses a URL, fail closed and fail open, and in the subagent gate's fallback. Under
  `auto`, such an `OLLAMA_URL` is an `ERROR`, with no fallback to another backend. An `@`
  in the path or query counts as well, so such a URL is refused too.
- **A percent-encoded `@` is a userinfo delimiter.** `http://vu:<password>%40host/...`, and
  the same with `%EF%BC%A0` or `%EF%B9%AB` (the percent-encoded `＠` U+FF20 and `﹫`
  U+FE6B), any case, showed the password in the block message, both logs, the verdict
  files and the notifier text. urllib percent-decodes the host part, and a proxy receives
  the URL as written. Redaction now counts these forms as an `@`, in both gates and in the
  subagent gate's fallback, and such a URL is refused as above.
- Tests: `tests/test_fail_closed_paths.py` X-15 points `http_proxy` / `https_proxy` at a
  local recording listener on a free 127.0.0.1 port. With URLs that carry userinfo, it
  checks that nothing at all reaches the listener: ASCII, fullwidth and percent-encoded
  `@`, http and https, user only, and a `/` in the password. It covers judges `auto`,
  `ollama`, `anthropic` and `openai-compatible`, fail closed and fail open, both gates and
  the subagent gate alone. A control checks that a URL without userinfo does reach the
  listener: POST, CONNECT and the `auto` probe's GET. A unit check replaces urllib's
  `Request` and `urlopen` and confirms that neither is called. The X-14 compat units add a
  password holding a percent-encoded compatibility `@`; the NFKC of the decoded userinfo
  is what `_scrub` must match.

### Documentation
- README: the redaction paragraph names the percent-encoded `@` forms. The old sentence
  "such a URL never reaches the server" is replaced by the refusal rule above.
- docs/SBOM.md: the standard-library table adds `unicodedata`, `urllib.parse` and
  `__future__`, and names the optional `_vendor/harness/` modules `emit` and `gates`.
  `docs/bulletproof-validation-gate.cyclonedx.json`: the module list is the measured
  imports of the three shipped scripts. Its runtime note says CPython >= 3.9 (it said
  3.8) and names all three judge backend kinds.

## 0.3.4 — 2026-11-05

Fixes from a re-verification of 0.3.3: a password leak for an `OLLAMA_URL` that uses a
compatibility form of `@`; upgrade.

### Fixed
- **No password survives redaction behind a fullwidth or small `@`.** In
  `http://vu:<password>＠host/...` (U+FF20, or `﹫` U+FE6B) the redaction looked only for an
  ASCII `@` and kept the URL whole, while urllib NFKC-normalizes the URL, sees the `@` and
  refuses it. The reason then carried the password into the block message, both logs, the
  verdict files and the notifier text, with judges `auto`, `ollama`, `anthropic` and
  `openai-compatible` and both gates. Redaction now splits the NFKC form of the URL (the
  form urllib judges) in both gates and in the subagent gate's fallback, so fullwidth `：` and `／` count too, and every shown URL is built from that
  split. The exception-text scrubber matches in NFKC form as well. The same rule covers
  `OLLAMA_URL`, `VALIDATION_GATE_ANTHROPIC_URL` and `VALIDATION_GATE_OPENAI_BASE_URL`.
- **The `auto` probe no longer shows part of a password that holds `/`.** For an
  `OLLAMA_URL` that does not end in `/api/generate`, the probe named the `/api/tags` URL it
  derived by cutting at the first `/`, so `http://vu:<password>/x@host/y` showed
  `http://vu:<password>/api/tags`. The reason now names the tags URL of the redacted URL.
- Tests: `tests/test_fail_closed_paths.py` X-14 compat (`＠`, `﹫`, `：`, `／`, a fullwidth
  scheme, no scheme, mixed ASCII and compatibility `@`, a `/` in the password), judges
  `auto`, `ollama`, `anthropic` and `openai-compatible`, fail closed and fail open, both
  gates and the subagent gate alone.

### Documentation
- README: the redaction paragraph states the NFKC rule, and that the main gate blocks on
  a malformed URL only at the default `COMPLETION_GATE_FAIL_CLOSED=1` (with `0` it lets
  the turn through, logs it and notifies).

## 0.3.3 — 2026-11-05

Fixes from a re-verification of 0.3.2: one crash that let a claim pass unjudged with the
judge pinned to `ollama`, and one password leak for an unusual `OLLAMA_URL`; upgrade.

### Fixed
- **A malformed `OLLAMA_URL` no longer crashes a gate with `VALIDATION_GATE_JUDGE=ollama`.**
  An unclosed or malformed IPv6 literal (`http://[::1/api/generate`, `http://[::1]x/...`)
  made urllib raise `ValueError` while the request was being built, outside any error
  handling, so both gates exited rc 1 with no decision (the fail-closed main gate let the
  stop through unjudged). Building the request is now part of the guarded call in both gates
  and in the subagent gate's fallback: it is an `ERROR` verdict (the main gate blocks; the
  subagent gate follows `SUBAGENT_GATE_FAIL_CLOSED`). Tests cover malformed IPv6, unclosed
  brackets, empty hosts, ports over 65535, spaces, tabs, CR/LF, DEL, ESC and NUL, with both
  gates and judges `auto` and `ollama` (`tests/test_fail_closed_paths.py` X-13).
- **No password survives redaction when it contains `://`.** For a URL with no scheme such
  as `vu:<password>://x@host`, the redaction took `vu:<password>` for the scheme and kept it
  in the block message, both logs, the verdict files and the notifier text. Redaction now
  drops everything up to the last `@` except a leading `http://` or `https://`, in both
  gates and the subagent gate's fallback, and the exception-text scrubber uses the same
  split (X-14: `://`, `@` and `:` in the password, several `@`, no scheme, other schemes).

## 0.3.2 — 2026-11-04

Fixes from a re-verification of 0.3.1. One closes a crash that let a claim pass unjudged
and printed the `OLLAMA_URL` password; upgrade.

### Fixed
- **An `OLLAMA_URL` that urllib cannot open no longer crashes a gate.** With the default
  judge `auto`, a URL with a `user:password@` part and no port (for example
  `https://user:pass@host/api/generate`), or with a port that is not a number, raised
  `http.client.InvalidURL` in the Ollama probe. Both gates exited with a traceback, printed
  no decision (so the stop went ahead unjudged in the fail-closed main gate), and the
  traceback held the password. The HTTP helper now turns every exception into a judge
  error, the probe never raises, and an exception while resolving the judge is an `ERROR`
  verdict in both gates (the main gate blocks; the subagent gate follows
  `SUBAGENT_GATE_FAIL_CLOSED`).
- **URL credentials are redacted everywhere.** The 0.3.1 redaction missed a URL written
  without a scheme and the subagent gate's fallbacks (used when `completion_claim_gate.py`
  cannot be imported), which put the URL as configured into the block message, the log
  and the verdict file. Exception text that can carry the URL is no longer echoed.
- **A huge timeout no longer fails the subagent gate open.** A timeout of about 1e10 s or
  more raised `OverflowError` in the socket call, an `ERROR` verdict that passes the report
  by default. Every timeout setting is now clamped to at most 3600 s.

### Docs
- README: timeouts are whole seconds from 1 to 3600 (a value below 1 becomes 1; it does
  not fall back to the default, as 0.3.1 said); the gates do not send URL credentials.
- ADMINISTRATOR.md: a main-gate verdict is `PASS`, `FAIL` or `ERROR` (`UNPARSEABLE` is gone
  since 0.3.1).

## 0.3.1 — 2026-11-04

Fixes from a claim audit of 0.3.0. Two of them close fail-open paths (the verdict check and the timeout crash); upgrade.

### Fixed
- **A judge reply whose `verdict` is neither `PASS` nor `FAIL` no longer passes.** A
  well-formed JSON reply such as `{"verdict":"N/A"}`, or one with no `verdict`, used to be
  recorded as `UNPARSEABLE` and let through, so prompt-injected text only had to make the
  judge print any other word. The shared parser (`parse_verdict_text`) now refuses it: it
  is a verifier `ERROR`, which blocks in the main gate (fail closed) and follows
  `SUBAGENT_GATE_FAIL_CLOSED` in the subagent gate. `pass` / `Fail` in any case still parse.
- **The "could not verify" block is now recognised as the gate's own.** `OWN_SIGNATURES`
  lacked the verifier-ERROR block text (also used by the backstop and by the "Configure a
  judge backend" block), so while the judge stayed down every continuation was judged and
  blocked again. The documented "one block per turn chain" now holds for that block too.
- **A non-integer timeout setting no longer crashes a gate.** `OLLAMA_VERIFIER_TIMEOUT_S`,
  `GEMINI_VERIFIER_TIMEOUT_S` and `SUBAGENT_GATE_TIMEOUT_S` went through a bare `int()`,
  so `60.0` (a valid JSON number in the config file) raised at import, the hook printed no
  decision and the claim passed unjudged. All timeouts now accept a number (a fraction is
  dropped) and fall back to the default on anything unparseable.
- An Ollama HTTP error status (for example 500) is reported as "Ollama at <url> returned
  HTTP 500" instead of "Ollama unreachable"; the error response is closed.
- **A `user:password@` part of `OLLAMA_URL` is no longer echoed.** The Ollama outage
  reasons and hints embedded the URL as configured, so credentials in it reached the block
  message, the log and the verdict file; they are now redacted like the other backends' URLs.
- The outage hint names the config file actually in use (for example an administrator's
  `validation-gate.json`) instead of always the per-user path.

### Docs
- SECURITY.md: supported versions list 0.3.x; a **Judge backend** trust boundary states
  that the default `auto` may send the claim and transcript excerpt to Anthropic through
  your `claude` login when Ollama is not usable (pin `VALIDATION_GATE_JUDGE=ollama` to stay
  local); the "local-only default" sentence is corrected. ADMINISTRATOR.md "What leaves
  the machine" states the same condition.
- README / ADMINISTRATOR / HOW-TO-USE / OVERVIEW, `install.sh` and the `hooks.json`
  description no longer describe the judge as Ollama-only.
- README: config lookup stops at a missing `VALIDATION_GATE_CONFIG`; timeouts are whole
  seconds; claude-cli judge latency (about 10-30 s); the ancestry check is skipped where
  ancestry cannot be read; a SIGKILLed gate can leave a `vg-judge-*` directory; the
  one-step install is shown as `claude plugin install … --marketplace …`.
- INSTALL / ADMINISTRATOR: the `USER` login rule was measured on macOS.
- docs/scan/scan-report.md carries its own "covers 0.1.x" banner and states both scores
  and the two skipped scanners. SBOM lists `pwd`.
- Internal review and tracker identifiers and private measurement figures were removed
  from code comments, `stop_chain.py` and tests; the 0.2.0 heading lost its internal label.

### Changed
- `stop_chain.py` comments only (no code change); its pinned SHA-256 in
  `tests/test_static_contract.py` is updated. Products that vendor it must re-vendor.

### Tests
- `tests/test_fail_closed_paths.py` (X-01..X-08). T-08 and U-25 now expect the HTTP-status
  wording.

## 0.3.0 — 2026-10-29

### Added
- **Selectable judge backend: `VALIDATION_GATE_JUDGE`** = `auto` (default) | `ollama` |
  `claude-cli` | `anthropic` | `openai-compatible`, each with its own model and timeout
  settings (README "Choosing a judge backend").
  - `ollama`: the 0.2.x behaviour, unchanged (same request, same judge lock, same hints).
  - `claude-cli`: your Claude subscription through `claude -p --model haiku`, isolated:
    run from a fresh temp dir with `--setting-sources project --strict-mcp-config
    --tools "" --disable-slash-commands --no-session-persistence` and a fixed system
    prompt, the prompt on stdin, `ANTHROPIC_API_KEY` / `ANTHROPIC_AUTH_TOKEN` removed from
    its environment.
  - `anthropic`: the Messages API (`claude-haiku-5-5`, `anthropic-version: 2026-10-21`),
    key from the environment variable named by `VALIDATION_GATE_ANTHROPIC_KEY_ENV`.
  - `openai-compatible`: any `/chat/completions` endpoint (OpenAI, Gemini's
    OpenAI-compatible endpoint, OpenRouter, LM Studio, vLLM): base URL, key variable, model.
  - `auto`: Ollama answering with the model → `claude` CLI logged in with a Claude
    subscription → `anthropic`, then `openai-compatible`, **only** with
    `VALIDATION_GATE_ALLOW_METERED=1` and the key variable set → otherwise blocked (fail
    closed) with a one-line "Configure a judge backend: ..." message. A metered API is
    never chosen silently.
- **Recursion guard `VALIDATION_GATE_IN_JUDGE`** (environment only): set for every judge
  process the gate starts; a gate that sees it passes through at once, so a `claude -p`
  judge session that loads this gate (for example from managed settings) never judges.
- **Recursion guard that survives `env -i` launchers:** each judge runs in
  `<system temp dir>/vg-judge-XXXX` with a 0600 marker naming the starting gate's pid; a
  gate whose payload cwd (or own cwd) is such a directory, with a regular, same-user, 0600
  marker whose pid is one of its ancestors, passes through at once, and no gate starts a
  judge while either signal is present. A project named `vg-judge-x` elsewhere, or a
  symlinked, wrong-mode or copied marker, does not bypass the gate. The directory is
  removed after success, timeout and error. (Found by review: with only the variable, a
  hardened `env -i` install pinned to `claude-cli` nested judge calls.)
- **`claude-cli` works under `env -i HOME PATH` launchers:** the CLI finds its login only
  when `USER` is set, so the gate now fills a missing `USER` / `LOGNAME` for the judge
  process from the password database for its uid (nothing else is copied in). INSTALL and
  ADMINISTRATOR list the variables a hardened launcher must pass for each backend. README
  states the accepted limit of the recursion guard: a same-user process can forge the
  marker (the gate is advisory, see SECURITY.md).
- **Judge lock race fixed:** on macOS two gates creating the lock file at the same moment
  could get a spurious `ENOENT` from `openat(O_CREAT)` (about 1 in 3 opens in a fresh
  state dir), report the lock untrusted and judge unserialized. That one error is now
  retried (5 times, 10 ms apart); every ownership/mode/link check still applies. Test L-10.
- One shared verdict parser (`parse_verdict_text`) and one prompt for every backend; the
  judged text is always in the user/content role inside the per-call nonce fences.
- Verdict files record `backend` (and `model` for the non-Ollama backends); telemetry
  events carry `verifier_backend`.
- `tests/test_judge_backends.py` (J-01..J-52): fake `claude` CLI on `PATH`, fake Anthropic
  and OpenAI-compatible servers, the `auto` order and its metered opt-in, fail-closed
  errors and timeouts, the recursion guard, and API keys never reaching stdout, stderr,
  logs or verdict files. The fake Ollama answers the `GET /api/tags` probe.

### Changed
- **Privacy:** under the default `auto`, when Ollama is not running or lacks the model and
  the `claude` CLI is logged in with a Claude subscription, claims are judged by Anthropic
  through that login (0.2.x blocked them as "could not verify"). Set
  `VALIDATION_GATE_JUDGE=ollama` to stay local-only.
- `auto` adds a probe per judged claim: `GET /api/tags` on Ollama (2 s cap) and, only if
  that fails, `claude auth status --json` (5 s cap). Pinning a backend skips it.
- An Ollama reply whose JSON is not an object is now reported as "Ollama parse error: the
  verdict is not a JSON object" (0.2.x: "Ollama call failed: TypeError"). Still an ERROR.

### Cost
- `ollama`: free. `claude-cli`: counts against your Claude subscription's usage limits, no
  API bill. `anthropic` / hosted `openai-compatible`: **metered**, billed per judged claim
  (one prompt of a few KB plus a one-line reply). `auto` never selects a metered API
  without `VALIDATION_GATE_ALLOW_METERED=1`.

### Migration
- **Existing Ollama users change nothing**: with Ollama running and the model pulled,
  `auto` picks Ollama, exactly as before. To keep the 0.2.x guarantee that nothing leaves
  the machine even while Ollama is down, set `VALIDATION_GATE_JUDGE=ollama` (environment
  or config file).
- Hardened installs that run hooks under `env -i`: pin `VALIDATION_GATE_JUDGE` in
  `validation-gate.json` next to the gates (there is no `PATH` or API key under `env -i`).

## 0.2.1 — 2026-10-29

### Changed
- **The fail-closed block message says what to fix.** It now tells three cases apart:
  connection refused (Ollama is not running: install hint and `ollama serve`), HTTP 404
  "model not found" (the model is not pulled: `ollama pull <configured model>`; 0.2.0
  mislabelled this as "Ollama unreachable"), and any other error (timeout, HTTP 500,
  unparseable reply: `ollama ps`). Every message names `OLLAMA_URL`,
  `OLLAMA_VERIFIER_MODEL`, the config file and the `COMPLETION_GATE_FAIL_CLOSED=0`
  opt-out. With `SUBAGENT_GATE_FAIL_CLOSED=1` the subagent gate gives the same hints and
  names `SUBAGENT_GATE_MODEL`. Verdict files record the case as `error_kind`.
- **`SubagentStop` hook timeout lowered from 600 s to 330 s** (the gate's own 300 s
  watchdog plus a 30 s margin) in `hooks/hooks.json`, `settings.snippet.json` and
  `install.sh`. A stuck subagent gate can no longer hold the parent turn for 10 minutes.
  **Migration:** if you registered the hooks by hand from an 0.2.0 snippet, change the
  `SubagentStop` `"timeout"` to `330`. Plugin installs pick it up with `/plugin update`.
- **The optional confirmer also loses `GOOGLE_API_KEY`**, not just `GEMINI_API_KEY`, so it
  cannot fall back to a metered Gemini key through either variable.

### Docs
- README "Hardware": sizes for the default and recommended models, memory guidance for
  `gemma4:26b`, and what happens when the judge is slower than the 60 s verifier timeout.
- ADMINISTRATOR: parallel subagents serialise on the judge lock.

### Tests
- `tests/test_outage_hints.py` (O-01..O-04): stub Ollama on a free port answering
  connection refused, 404 "model not found", 404 unknown path and 500.
- `test_privacy_defaults` P-09: neither key variable reaches the opted-in confirmer.
- `test_hook_registration`: shipped timeouts at most 60 s above each gate's bound (M-01,
  M-02); install.sh and the docs state the same shipped values (M-05).

## 0.2.0 — 2026-10-29

The production gates, hardened through months of daily use since 0.1.x was cut,
replace the 0.1.x single-file snapshot. This is a large behaviour change; read **Migration** below.

### Added
- **Claude Code plugin packaging**: `.claude-plugin/plugin.json`, a single-plugin
  `.claude-plugin/marketplace.json`, and `hooks/hooks.json` registering both hooks with
  `${CLAUDE_PLUGIN_ROOT}` paths. Install with
  `/plugin marketplace add BulletproofSoftwareAI/bulletproof-validation-gate` then
  `/plugin install validation-gate@bulletproof-validation-gate`; updates arrive with
  `/plugin update`.
- **`SubagentStop` gate** (`subagent_completion_gate.py`): judges a subagent's final
  report before the orchestrating agent relays it, requiring checkable citations
  (file:line, command + output, URL + status). Fails open by default;
  `SUBAGENT_GATE_FAIL_CLOSED=1` blocks instead (new).
- **`stop_chain.py`**: on a `stop_hook_active` continuation the gate reads the
  transcript and passes only if *its own* block caused it, so a sibling Stop gate's
  block no longer exempts it. This repository is now the canonical source of
  `stop_chain.py`; other gates vendor a pinned copy (SHA-256 pinned in
  `tests/test_static_contract.py`).
- **Config file**: every setting can also be a key in a JSON file —
  `$VALIDATION_GATE_CONFIG`, else `validation-gate.json` next to the gates, else
  `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate/config.json` (first found wins; must
  not be group/world-writable). Needed where hooks run under `env -i`.
  `config.example.json` shows the keys.
- **90-second hook budget** with per-step clamps and a SIGALRM backstop that answers
  before Claude Code's timeout would silently discard the hook's output.
- **Judge lock**: verifier calls from both gates are serialised through an owner-only
  `flock` file (`~/.claude/state/judge-lock/`); a wait that runs out proceeds rather
  than failing.
- **Audited machine-JSON skip** (macOS): a pure JSON final message from a genuine
  `claude -p` session is not judged, and a verdict file records the skip.
- **Optional cloud second opinion** (`GEMINI_VERIFIER_CONFIRM=1`, **off by default**):
  a local FAIL is confirmed by a CLI (`GEMINI_VERIFIER_CMD`, default `agy`) before the
  turn is blocked. The Gemini API-key variable is stripped from its environment.
- **Optional pre-registered gates and telemetry** via `_vendor/harness/{gates,emit}.py`
  next to the scripts (absent in a plain install).
- `COMPLETION_GATE_SKIP_HEADLESS=1` (environment only) for unattended runs.
- Hermetic unittest suite (about 190 tests: fake Ollama, fake confirmer and notifier,
  temp `HOME`), including `tests/test_privacy_defaults.py`, which proves that under
  default settings no process is started and nothing but the configured Ollama is
  contacted. `tests/test_gate.sh` is now a fake-verifier smoke test (no Ollama needed).

### Changed
- **The main gate now fails CLOSED when the verifier is down** (unreachable, timed out,
  unparseable reply): the claim is blocked once with a "could not verify — availability
  problem" message. 0.1.x let it through unless `VALIDATION_GATE_STRICT=1`. Switch:
  `COMPLETION_GATE_FAIL_CLOSED=0` (the 0.1.x `VALIDATION_GATE_STRICT` is still read when
  the new name is unset).
- **Hook timeouts are seconds.** The shipped `Stop` registration is `"timeout": 90`
  (0.1.x documented `35000`, i.e. almost ten hours); `SubagentStop` is `600`.
- **Verdict and log locations**: everything lives under `VALIDATION_GATE_STATE_DIR`
  (default `${CLAUDE_CONFIG_DIR:-~/.claude}/validation-gate`): verdicts in
  `completion/` and `subagent/`, logs `completion_gate.log` and `subagent_gate.log`.
  0.1.x used `verdicts/` and `gate.log`. Directories are 0700, files 0600 (0.1.x wrote
  world-readable verdicts).
- `OLLAMA_VERIFIER_TIMEOUT_S` default 20 → 60 (always clamped to the hook budget).
- The notifier (`VALIDATION_GATE_NOTIFY`) also fires on verifier outages, and its body
  says what the gate actually did (`BLOCKED` or `let the turn through`).
- Verifier labels distinguish timeout / unreachable / parse error honestly; HTTP error
  bodies are never echoed.
- Python 3.9+ (was 3.8+). macOS or Linux; Windows is not supported.

### Kept from 0.1.x
- Randomised per-call prompt fences and the "data under review" instruction (now in
  both gates' prompts), defensive handling of non-object payloads and wrong-typed
  fields, the notification-matches-decision fix, `llama3.2:3b` as the default model,
  and the configurable verdict/log/notify paths (`VALIDATION_GATE_VERDICT_DIR`,
  `VALIDATION_GATE_LOG`, `VALIDATION_GATE_NOTIFY`).

### Migration from 0.1.x
1. Plugin users: remove your manual `Stop` entry from `settings.json`, then install the
   plugin. Manual users: change the `Stop` timeout from `35000` to `90` and add the
   `SubagentStop` entry (`./install.sh` prints both).
2. If you relied on fail-open, set `COMPLETION_GATE_FAIL_CLOSED=0`.
3. Old verdicts stay in `~/.claude/validation-gate/verdicts/`; new ones go to
   `.../completion/`. Set `VALIDATION_GATE_VERDICT_DIR` to keep the old directory.
4. For real protection pull a larger model (`ollama pull gemma4:26b`) and set
   `OLLAMA_VERIFIER_MODEL`; the 3B default judges poorly.

### Known gaps
- The Code Hardener scan report in `docs/scan/` and the media in `media/` describe
  0.1.x and have not been regenerated.

## 0.1.0 — 2026-07-27

Initial public snapshot: a single `Stop` hook script (`completion_claim_gate.py`) with a
local Ollama verifier, fail-open by default, `VALIDATION_GATE_STRICT` to fail closed.
