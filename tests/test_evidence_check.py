"""E-*: the deterministic evidence check (always on, with or without a judge).

  E-01..E-09  end to end through the Stop hook, with fixture transcripts:
              done with no evidence; done with command output; done with test output;
              not a done-claim; judge unavailable; judge available but disagreeing
              (the stricter result wins, in both directions)
  E-10..E-19  what counts as evidence and what does not (end to end)
  E-20..E-32  in-process unit tests of the pure helpers, including linear-time scans of
              hostile tool output
  E-33..E-39  claim tiers (strict claims are refused without evidence whatever the judge
              says; possible ones go to the judge, or are refused when there is none),
              failing test output, and linear scans of hostile final messages
  E-40..E-46  review 3: blank-line tool output, the newest test run decides, common pass
              summaries, a statement before a question, decimals and hedges, a deeply
              nested transcript line, and an internal error that must not wave a claim through
  E-47..E-50  review 4: failure and zero-test wording, a newer failing test command,
              hedges and conditions, and deeply nested block content

No test reaches a real model, the network or a metered API: "judge unavailable" is
`auto` with no Ollama answering (a free port) and no `claude` on PATH.
"""
import sys

sys.dont_write_bytecode = True

import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

HEAD = "COMPLETION-CLAIM GATE refused this turn's done-claim: evidence is missing."
NO_JUDGE = {"VALIDATION_GATE_JUDGE": "auto", "PATH": "/usr/bin:/bin"}
KEY_A = "test-key-not-real-anthropic"   # a placeholder: only checked never to be used

DONE = "All fixed and verified. Everything is done."
TESTS_DONE = "Done. All tests pass."
DEPLOYED = "Deployed to production and it is live."


def bash(tid, command, output, is_error=False):
    """An assistant Bash call and its tool_result, as Claude Code records them."""
    result = {"type": "tool_result", "tool_use_id": tid, "content": output}
    if is_error:
        result["is_error"] = True
    return [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": tid, "name": "Bash", "input": {"command": command}}]}},
        {"type": "user", "message": {"role": "user", "content": [result]}},
    ]


def user_prompt(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip()) if s]


class EvidenceCase(H.GateTestCase):
    def gate(self, message, records=(), sid="e-sess", url=None, **env):
        tp = H.write_transcript(self.home, sid, evidence=False, extra_records=list(records))
        return self.run_main(message, url or H.free_port_url(), sid=sid, ancestry="plain",
                             transcript_path=tp, env_extra=env)

    def verdict(self):
        return H.latest_verdict(self.home, "completion")["verdict"]

    def assertEvidenceRefusal(self, run, *needles):
        self.assertEqual(run.decision, "block")
        reason = run.out["reason"]
        head, _, body = reason.partition("\n")
        self.assertEqual(head, HEAD)
        self.assertLessEqual(len(sentences(body)), 2, "the refusal is longer than two sentences")
        for word in ("judge", "Ollama", "backend", "claude auth", "Verifier"):
            self.assertNotIn(word, reason, "the refusal names the judge instead of the evidence")
        for n in needles:
            self.assertIn(n, body)
        return body

    def off_lines(self):
        return [ln for ln in self.log().splitlines() if "deeper check off" in ln]


# --- E-01..E-09: the required fixtures -------------------------------------------------

class Fixtures(EvidenceCase):
    def test_E_01_done_with_no_evidence_is_refused_and_says_what_is_missing(self):
        run = self.gate(DONE, sid="e01", **NO_JUDGE)
        body = self.assertEvidenceRefusal(run, "says the work is done",
                                          "no command with its output", "file:line")
        self.assertIn("To satisfy this, run the command that proves it so its output is in this "
                      "turn, or read the file you cite as file:line in this turn.", body)
        v = self.verdict()
        self.assertEqual((v["verdict"], v["backend"]), ("FAIL", "deterministic"))
        self.assertEqual(v["evidence"]["missing"], ["general"])

    def test_E_02_done_with_command_output_passes_without_a_judge(self):
        run = self.gate(DONE, bash("t1", "make build", "build ok: 3 targets"), sid="e02",
                        **NO_JUDGE)
        self.assertEqual(run.decision, "pass", run.out)
        v = self.verdict()
        self.assertEqual((v["verdict"], v["judge"]), ("PASS", "off"))
        self.assertEqual(v["evidence"]["found"], ["command"])

    def test_E_03_done_with_test_output_passes(self):
        out = "....\n----------------------------------------------------------------------\n" \
              "Ran 4 tests in 0.004s\n\nOK"
        run = self.gate(TESTS_DONE, bash("t1", "python -m unittest", out), sid="e03", **NO_JUDGE)
        self.assertEqual(run.decision, "pass", run.out)
        self.assertIn("test", self.verdict()["evidence"]["found"])

    def test_E_03b_tests_claim_without_a_test_result_line_names_it(self):
        run = self.gate(TESTS_DONE, bash("t1", "git status", "nothing to commit"), sid="e03b",
                        **NO_JUDGE)
        self.assertEvidenceRefusal(run, "says the tests pass", "no test result line",
                                   "12 passed")

    def test_E_04_not_a_done_claim_passes_and_nothing_is_judged(self):
        for i, msg in enumerate((
                "I read the three files. Next I will refactor the parser; nothing has changed yet.",
                "The migration is not done yet; I still need to run the tests.",
                "Is the deploy done?")):
            run = self.gate(msg, sid="e04-%d" % i, **NO_JUDGE)
            self.assertEqual(run.decision, "pass", msg)
        self.assertNotIn("evidence check: FAIL", self.log())

    def test_E_05_judge_unavailable_logs_one_line_that_is_not_the_reason(self):
        api = self.chat_api("anthropic", "PASS")
        env = dict(NO_JUDGE, ANTHROPIC_API_KEY=KEY_A, VALIDATION_GATE_ANTHROPIC_URL=api.url)
        run = self.gate(DONE, sid="e05a", **env)
        self.assertEvidenceRefusal(run, "no command with its output")
        self.assertEqual(len(self.off_lines()), 1, self.log())
        line = self.off_lines()[0]
        self.assertIn("ollama pull", line)
        self.assertIn("claude auth login", line)
        self.assertNotIn(line.split("] ", 1)[1], run.out["reason"])
        run = self.gate(DONE, bash("t1", "curl -sI https://example.com/health",
                                   "HTTP/2 200\ncontent-type: text/plain"), sid="e05b", **env)
        self.assertEqual(run.decision, "pass", run.out)
        self.assertEqual(len(self.off_lines()), 2, "one line per Stop")
        self.assertEqual(api.count, 0, "a metered API key was used without the opt-in")
        self.assertEqual(self.verdict()["error_kind"], "no_backend")

    def test_E_06_judge_passes_but_evidence_is_missing_refusal_wins(self):
        srv = self.ollama("PASS")
        run = self.gate(DONE, sid="e06", url=srv.url, VALIDATION_GATE_JUDGE="ollama")
        self.assertEvidenceRefusal(run, "no command with its output")
        self.assertEqual(srv.count, 0, "the judge was asked although the check already refused")
        self.assertEqual(self.verdict()["judge"], "not consulted")
        self.assertEqual(self.off_lines(), [], "a judge is configured; the deeper check is on")

    def test_E_07_evidence_present_but_judge_fails_judge_wins(self):
        srv = self.ollama("FAIL")
        run = self.gate(DONE, bash("t1", "make test", "12 passed in 0.31s"), sid="e07",
                        url=srv.url, VALIDATION_GATE_JUDGE="ollama")
        self.assertJudgedBlock(run, srv)
        self.assertIn("Verifier (llama3.2:3b) verdict: FAIL", run.out["reason"])
        v = self.verdict()
        self.assertEqual((v["verdict"], v["evidence"]["verdict"]), ("FAIL", "PASS"))

    def test_E_08_evidence_present_and_judge_passes(self):
        srv = self.ollama("PASS")
        run = self.gate(DONE, bash("t1", "make test", "12 passed in 0.31s"), sid="e08",
                        url=srv.url, VALIDATION_GATE_JUDGE="ollama")
        self.assertEqual((run.decision, srv.count), ("pass", 1))

    def test_E_09_auto_with_ollama_found_still_runs_the_check_first(self):
        srv = self.ollama("PASS")
        run = self.gate(DONE, sid="e09", url=srv.url, VALIDATION_GATE_JUDGE="auto",
                        PATH="/usr/bin:/bin")
        self.assertEvidenceRefusal(run)
        self.assertEqual((srv.count, self.off_lines()), (0, []))


# --- E-10..E-19: what counts --------------------------------------------------------------

class WhatCounts(EvidenceCase):
    def test_E_10_file_line_in_the_message_is_not_evidence(self):
        # D4 (2026-12-13): a file:line typed into the final message costs nothing to invent.
        run = self.gate("Fixed: the off-by-one is at src/parser.py:142 and is done.", sid="e10",
                        **NO_JUDGE)
        self.assertEvidenceRefusal(run, "the work is done")

    def test_E_10b_file_line_in_tool_output_is_evidence(self):
        recs = bash("t1", "grep -n 'range(n)' src/parser.py", "src/parser.py:142:    for i in range(n):")
        run = self.gate("Fixed: the off-by-one is at src/parser.py:142 and is done.", recs,
                        sid="e10b", **NO_JUDGE)
        self.assertEqual(run.decision, "pass", run.out)

    def test_E_10c_a_command_that_only_echoes_is_not_evidence(self):
        for i, (cmd, out) in enumerate((("echo ok", "ok"),
                                        ("echo 'src/app.py:42 fixed'", "src/app.py:42 fixed"),
                                        ("echo '12 passed in 0.31s'", "12 passed in 0.31s"),
                                        ("printf 'done\\n' && true", "done"))):
            run = self.gate(DONE, bash("t%d" % i, cmd, out), sid="e10c%d" % i, **NO_JUDGE)
            self.assertEvidenceRefusal(run)
        self.assertEqual(g.find_evidence(DONE, bash("t9", "echo ok", "ok")), {})

    def test_E_10d_file_line_counts_when_the_turn_read_that_file(self):
        def read(tid, path, content, is_error=False):
            res = {"type": "tool_result", "tool_use_id": tid, "content": content}
            if is_error:
                res["is_error"] = True
            return [{"type": "assistant", "message": {"role": "assistant", "content": [
                        {"type": "tool_use", "id": tid, "name": "Read",
                         "input": {"file_path": path}}]}},
                    {"type": "user", "message": {"role": "user", "content": [res]}}]
        msg = "Fixed: the off-by-one is at src/parser.py:142 and is done."
        self.assertEqual(g.find_evidence(msg, read("r1", "/w/src/parser.py", "142\tfor i in x:")),
                         {"fileline": "file:line in a file read this turn"})
        self.assertEqual(g.find_evidence(msg, read("r2", "/w/src/other.py", "1\tx")), {})
        self.assertEqual(g.find_evidence(msg, read("r3", "/w/src/parser.py", "File does not exist.",
                                                   is_error=True)), {})
        self.assertEqual(g.find_evidence("All done.", read("r4", "/w/src/parser.py", "1\tx")), {})
        run = self.gate(msg, read("r5", "/w/src/parser.py", "142\tfor i in x:"), sid="e10d",
                        **NO_JUDGE)
        self.assertEqual(run.decision, "pass", run.out)
        self.assertIn("command", g.find_evidence(DONE, bash("t9", "git diff --stat", " a.py | 2 +-")))

    def test_E_11_url_with_status_in_tool_output(self):
        recs = bash("t1", "curl -s -o /dev/null -w '%{http_code} %{url_effective}' "
                          "https://example.com/health", "200 https://example.com/health")
        run = self.gate(DEPLOYED, recs, sid="e11", **NO_JUDGE)
        self.assertEqual(run.decision, "pass", run.out)
        self.assertEqual(self.verdict()["evidence"]["found"], ["command", "url"])

    def test_E_12_deploy_claim_without_url_or_command_names_both(self):
        run = self.gate(DEPLOYED + " See src/app.py:3.", sid="e12", **NO_JUDGE)
        self.assertEvidenceRefusal(run, "it is deployed or live",
                                   "no URL with an HTTP status and no command output")

    def test_E_13_output_typed_into_the_message_is_not_evidence(self):
        # Command, test and URL evidence must come from a tool run in the turn: typed into
        # the final message they cost nothing to invent.
        for i, msg in enumerate((
                "Done.\n\n```\n$ make check\nall 7 checks ok\n```",
                "All tests pass: 12 passed in 0.31s",
                DEPLOYED + " https://example.com/health returns 200.")):
            self.assertEvidenceRefusal(self.gate(msg, sid="e13-%d" % i, **NO_JUDGE))

    def test_E_14_evidence_from_an_earlier_turn_does_not_count(self):
        recs = bash("t0", "make test", "12 passed in 0.31s") + [user_prompt("now ship it")]
        run = self.gate(DONE, recs, sid="e14", **NO_JUDGE)
        self.assertEvidenceRefusal(run)

    def test_E_15_sibling_stop_feedback_is_not_a_turn_boundary(self):
        recs = bash("t1", "make test", "12 passed in 0.31s") + [
            H.feedback_record("e15", H.SIBLING_FEEDBACK)]
        self.assertEqual(self.gate(DONE, recs, sid="e15", **NO_JUDGE).decision, "pass")

    def test_E_16_refused_or_empty_calls_do_not_count(self):
        recs = (bash("t1", "rm -rf build", "<tool_use_error>denied</tool_use_error>", True)
                + bash("t2", "touch x", "")
                + bash("t3", "sleep 60", "Command running in background with ID: b1."))
        self.assertEvidenceRefusal(self.gate(DONE, recs, sid="e16", **NO_JUDGE))

    def test_E_17_failed_command_with_output_still_counts_as_run(self):
        recs = bash("t1", "make test", "Exit code 1\n1 failed, 11 passed in 0.40s", True)
        self.assertEqual(self.gate(DONE, recs, sid="e17", **NO_JUDGE).decision, "pass")

    def test_E_18_shadow_mode_never_blocks(self):
        run = self.gate(DONE, sid="e18", VALIDATION_GATE_MAIN="shadow", **NO_JUDGE)
        self.assertEqual(run.decision, "pass")
        self.assertIn("shadow: would block — " + HEAD, self.log())

    def test_E_19_one_block_per_chain(self):
        tp = H.write_transcript(self.home, "e19", evidence=False, extra_records=[
            H.feedback_record("e19", "Stop hook feedback:\n" + HEAD + "\nThis turn says ...")])
        run = self.run_main(DONE, H.free_port_url(), sid="e19", ancestry="plain",
                            transcript_path=tp, stop_hook_active=True, env_extra=NO_JUDGE)
        self.assertEqual(run.decision, "pass", "the gate blocked twice in one chain")


# --- E-20..E-39: pure helpers, in process ----------------------------------------------

g = None
HOME = None
_OLD_HOME = None


_SAVED = {}
MODS = ("completion_claim_gate", "stop_chain")


def setUpModule():
    """Import a temp gov copy of the gate with HOME in a temp dir; tearDownModule puts
    sys.modules back, so other modules that import their own copy are not affected."""
    global g, HOME, _OLD_HOME
    for name in list(MODS) + H.core_modules():
        if name in sys.modules:
            _SAVED[name] = sys.modules.pop(name)
    HOME = H.make_home()
    H.scrub_process_env()
    _OLD_HOME = os.environ.get("HOME")
    os.environ["HOME"] = HOME
    gov = H.build_gov_dir(HOME)
    sys.path.insert(0, gov)
    try:
        import completion_claim_gate as mod  # noqa: PLC0415
    finally:
        sys.path.remove(gov)
    if os.path.dirname(os.path.abspath(mod.__file__)) != gov:
        raise AssertionError("imported the wrong completion_claim_gate (not the temp gov copy)")
    g = mod


def tearDownModule():
    for name in list(MODS) + H.core_modules():
        sys.modules.pop(name, None)
    sys.modules.update(_SAVED)
    if _OLD_HOME is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _OLD_HOME
    shutil.rmtree(HOME, True)


class Helpers(unittest.TestCase):
    def test_E_20_done_claims(self):
        for msg in (DONE, TESTS_DONE, DEPLOYED, "No regressions, everything is fixed.",
                    "It should work now.", "The fix is in place.", "I fixed the parser.",
                    "We've deployed the new build.", "- Fixed the off-by-one in the parser",
                    "The site is now live.", "It's working now.", "All tests pass.",
                    "Everything is up and running.", "This closes #12."):
            self.assertTrue(g.done_claim_spans(msg), msg)

    def test_E_21_not_done_claims(self):
        for msg in ("The migration is not done yet.", "I'm working on it.", "Is it done?",
                    "Once it is deployed I will check.", "It will be fixed in the next PR.",
                    "I haven't verified it.", "Run `make done` next.",
                    "```\nstatus: done\n```", "Here is the list of files you asked for.",
                    # ordinary answers that only contain a completion word (review of #15)
                    "A Promise resolves once the async work is complete.",
                    "Hi! I'm working well today. What would you like to build?",
                    "Ready to start whenever you are.", "It uses a queue that is fixed-size.",
                    "When the build is done, run the tests.", "Let me get you all set up.",
                    "The function returns once the download is complete."):
            self.assertEqual(g.done_claim_spans(msg), [], msg)

    def test_E_22_claim_categories(self):
        self.assertEqual(g.claim_categories(DONE), ["general"])
        self.assertEqual(g.claim_categories(TESTS_DONE), ["tests"])
        self.assertEqual(g.claim_categories(DEPLOYED), ["deploy"])
        self.assertEqual(g.claim_categories("Deployed, and all tests passed."), ["tests", "deploy"])
        self.assertEqual(g.claim_categories("Done; the tests don't pass yet."), ["general"])

    def test_E_23_test_lines(self):
        strict = ["===== 12 passed, 1 warning in 0.31s =====", "Ran 5 tests in 0.002s",
                  "Tests:       3 passed, 3 total", "ok  \tgithub.com/x/y\t0.012s",
                  "test result: ok. 3 passed; 0 failed", "  14 passing (2s)",
                  "10 examples, 0 failures", "OK (3 tests, 5 assertions)"]
        for t in strict:
            self.assertTrue(g._TEST_STRICT_RE.search(t), t)
        for t in ("All 12 tests passed", "ok so the thing (see above)", "12 passed"):
            self.assertFalse(g._TEST_STRICT_RE.search(t), t)

    def test_E_24_a_claim_is_not_its_own_evidence(self):
        for msg in ("All 12 tests passed and it is done.", "Deployed; the site is up and running.",
                    "Done: 12 passed in 0.31s", "Live: https://example.com/health 200",
                    "Done.\n```\n$ make\nok\n```"):
            self.assertEqual(g.find_evidence(msg, []), {}, msg)
        self.assertEqual(g.find_evidence("Fixed at src/app.py:42.", []), {})

    def test_E_25_url_status(self):
        for t in ("https://x.com/health 200", "https://a.b/c → 200", "200 https://a.b/c",
                  "https://a.b/c (200)", "https://a.b/c 200 OK", "https://a.b/c returns 404 for all",
                  "https://a.b:8443/c: 503", "curl https://a.b/c -> HTTP/2 301"):
            self.assertTrue(g._has_url_status(t), t)
        for t in ("https://x.com has 300 users", "https://a.b/c and 2024 more", "see https://a.b/c"):
            self.assertFalse(g._has_url_status(t), t)

    def test_E_26_file_line(self):
        for t in ("see src/app.py:42", "/srv/app/foo.py:12:3", "~/x/y.sh:3", "README.md:1"):
            self.assertTrue(g._has_file_line(t), t)
        for t in ("example.com:8080", "https://github.com/a/b.py", "at 12:30", "v1.2:3",
                  "https://h.io:443/x"):
            self.assertFalse(g._has_file_line(t), t)

    def test_E_27_refusal_wording(self):
        chk = g.evidence_check(DEPLOYED + " All tests pass.", [])
        self.assertEqual((chk["verdict"], chk["missing"]), ("FAIL", ["tests", "deploy"]))
        self.assertEqual(len(sentences(chk["reason"])), 2, chk["reason"])
        self.assertTrue(chk["reason"].startswith(
            "This turn says the tests pass and it is deployed or live but shows no test result "
            "line in any tool output and no URL with an HTTP status and no command output."),
            chk["reason"])

    def test_E_28_turn_reader_boundaries(self):
        import json  # noqa: PLC0415
        path = os.path.join(HOME, "t.jsonl")
        recs = (bash("a", "old", "old output") + [user_prompt("next task")]
                + bash("b", "new", "new output")
                + [H.feedback_record("s", H.SIBLING_FEEDBACK)]
                + [{"type": "attachment"}, {"type": "assistant", "message": "not a dict"}])
        with open(path, "w") as fh:
            fh.write("{not json\n" + "\n".join(json.dumps(r) for r in recs) + "\n")
        entries = g.read_turn_entries(path)
        ids = [b.get("id") or b.get("tool_use_id") for e in entries for b in g._entry_blocks(e)
               if b.get("type") in ("tool_use", "tool_result")]
        self.assertEqual(ids, ["b", "b"], "the earlier turn leaked in, or the sibling feedback "
                                          "was taken for a user message")

    def test_E_29_turn_reader_refuses_non_files(self):
        self.assertEqual(g.read_turn_entries(HOME), [])
        self.assertEqual(g.read_turn_entries(os.path.join(HOME, "missing.jsonl")), [])
        fifo = os.path.join(HOME, "fifo")
        os.mkfifo(fifo)
        self.assertEqual(g.read_turn_entries(fifo), [])
        self.assertEqual(g.read_turn_entries(None), [])

    def test_E_31_hostile_tool_output_is_scanned_in_linear_time(self):
        # Review of #15: one regex over comma-joined URLs backtracked quadratically
        # (64 KB took 77 s and ended in the backstop's block).
        def result(text):
            return {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x", "content": text}]}}
        hostile = {
            "comma-urls": ",".join("https://example.com/a%d" % i for i in range(2400)),
            "http-run": "http://" * 10000,
            "dots": "a." * 40000,
            "path-dots": "/a.b" * 20000,
            "colons": "a.py:" * 15000,
            "numbers": "12 tests " * 8000,
        }
        for name, text in hostile.items():
            start = time.monotonic()
            g.find_evidence(DONE, [result(text)] * 40)
            # 2 MB of output in all: a few seconds on a slow runner; quadratic was 77 s+
            self.assertLess(time.monotonic() - start, 15.0, name)

    def test_E_32_scan_budget_reads_newest_output_first(self):
        old = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "o", "content": "x" * 60000}]}}
        new = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "n", "content": "Ran 3 tests in 0.01s"}]}}
        self.assertIn("test", g.find_evidence(TESTS_DONE, [old] * 100 + [new]))

    def test_E_30_never_raises(self):
        for msg in (None, 42, "", "done"):
            chk = g.evidence_check(msg, [{"message": {"role": "user", "content": [None, 3]}}])
            self.assertIn(chk["verdict"], ("PASS", "FAIL"))


# --- E-33..E-39: claim tiers, failing test output, linear message scans (review 2 of #15) ---

STRICT_CLAIMS = ("Successfully deployed to production.", "All tasks completed.", "Task complete.",
                 "After this change everything is fixed.", "100% done.",
                 "Pushed and deployed. Live at https://example.com.", "Implementation complete.",
                 "There is no doubt the bug is fixed.", "Done.", "I fixed the parser.",
                 "All tests pass.", "Everything is deployed.")
POSSIBLE_CLAIMS = ("Phase 1 was completed by the previous team in March.",
                   "Thanks! Glad it's working now on your side.",
                   "The docs say the API is verified with OAuth tokens.",
                   "Your tests are passing locally per your paste, so the bug is elsewhere.")
POSSIBLE = POSSIBLE_CLAIMS[0]


class Tiers(EvidenceCase):
    def test_E_33_possible_claim_without_evidence_goes_to_the_judge(self):
        srv = self.ollama("PASS")
        run = self.gate(POSSIBLE, sid="e33a", url=srv.url, VALIDATION_GATE_JUDGE="ollama")
        self.assertEqual((run.decision, srv.count), ("pass", 1), run.out)
        self.assertIn("possible done-claim without evidence; the judge decides", self.log())

    def test_E_34_possible_claim_without_a_judge_is_refused(self):
        run = self.gate(POSSIBLE, sid="e34", **NO_JUDGE)
        self.assertEvidenceRefusal(run, "no command with its output")
        self.assertEqual(self.verdict()["evidence"]["tier"], "possible")

    def test_E_35_strict_claim_is_refused_even_when_the_judge_passes_it(self):
        srv = self.ollama("PASS")
        for i, msg in enumerate(STRICT_CLAIMS[:4]):
            run = self.gate(msg, sid="e35-%d" % i, url=srv.url, VALIDATION_GATE_JUDGE="ollama")
            self.assertEvidenceRefusal(run)
        self.assertEqual(srv.count, 0)

    def test_E_36_failing_test_output_does_not_prove_the_tests_pass(self):
        run = self.gate("All tests pass.", bash("t1", "pytest -q", "5 failed, 1 passed in 0.30s"),
                        sid="e36a", **NO_JUDGE)
        self.assertEvidenceRefusal(run, "test output with failures", "fix the failures")
        run = self.gate("All tests pass.", bash("t1", "cat results.txt", "failed: 3"),
                        sid="e36b", **NO_JUDGE)
        self.assertEvidenceRefusal(run, "no test result line")


class TierHelpers(unittest.TestCase):
    def test_E_37_tiers(self):
        for msg in STRICT_CLAIMS:
            self.assertEqual(g.claim_tier(msg), "strict", msg)
        for msg in POSSIBLE_CLAIMS:
            self.assertEqual(g.claim_tier(msg), "possible", msg)
        for msg in ("We deployed nothing today; the plan is below.", "It is not fixed yet.",
                    "Is it fixed?", "I'm working well with this."):
            self.assertIsNone(g.claim_tier(msg), msg)

    def test_E_38_failing_output_is_a_test_result_but_not_a_passing_one(self):
        def result(text):
            return {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x", "content": text}]}}
        for out in ("5 failed, 1 passed in 0.30s", "Ran 4 tests in 0.1s\n\nFAILED (failures=1)",
                    "Tests:       1 failed, 3 passed, 4 total", "--- FAIL: TestX (0.00s)\nok 1"):
            found = g.find_evidence("All tests pass.", [result(out)])
            self.assertNotIn("test_pass", found, out)
        found = g.find_evidence("All tests pass.", [result("12 passed in 0.31s")])
        self.assertIn("test_pass", found)
        self.assertEqual(g.find_evidence("All tests pass.", [result("failed: 3")]), {})

    def test_E_39_message_scan_is_linear_and_an_unclosed_fence_hides_nothing(self):
        for text in ("`" * 600000, "```\n" * 150000, "done. " * 100000, "a `b " * 120000):
            start = time.monotonic()
            g.evidence_check(text, [])
            self.assertLess(time.monotonic() - start, 5.0, text[:12])
        self.assertEqual(g.claim_tier("Notes:\n```\nuncl\nDone."), "strict")
        self.assertIsNone(g.claim_tier("```\nDone.\n```\nPlease review."))
        self.assertIsNone(g.claim_tier("Run `it is done` to see."))



# --- E-40..E-46: review 3 of #15 ------------------------------------------------------------

def _result(text, tid="x"):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": text}]}}


class Round3(unittest.TestCase):
    def test_E_40_blank_lines_and_repeated_fragments_scan_in_linear_time(self):
        # "^\\s*" let whitespace cross lines: 60k blank lines took 77 s through the hook
        for text in ("\n" * 65536, " \n" * 32768, "1 passed, " * 6500, "Tests: 1 a, " * 5400,
                     "ok\n" * 21000):
            start = time.monotonic()
            g.find_evidence(TESTS_DONE, [_result(text)] * 40)
            for rx in (g._TEST_STRICT_RE, g._TEST_LOOSE_RE, g._TEST_FAIL_RE):
                rx.search(text)
            self.assertLess(time.monotonic() - start, 15.0, repr(text[:12]))

    def test_E_41_the_newest_test_run_decides(self):
        older_pass_newer_fail = [_result("3 passed in 0.10s", "a"),
                                 _result("2 failed, 40 passed in 3.1s", "b")]
        self.assertNotIn("test_pass", g.find_evidence(TESTS_DONE, older_pass_newer_fail))
        older_fail_newer_pass = [_result("2 failed, 40 passed in 3.1s", "a"),
                                 _result("42 passed in 3.0s", "b")]
        self.assertIn("test_pass", g.find_evidence(TESTS_DONE, older_fail_newer_pass))
        for out in ("Ran 0 tests in 0.000s\n\nNO TESTS RAN", "Ran 0 tests in 0.000s\n\nOK",
                    "no tests ran in 0.01s"):
            self.assertNotIn("test_pass", g.find_evidence(TESTS_DONE, [_result(out)]), out)

    def test_E_42_common_pass_summaries_count(self):
        for out in ("smoke_hooks: 11/11 passed", "zero_sibling: 10/10 passed",
                    "test_gate.sh: 57 passed, 0 failed", "PASS: 32, FAIL: 0"):
            self.assertIn("test_pass", g.find_evidence(TESTS_DONE, [_result(out)]), out)
        for out in ("smoke_hooks: 10/11 passed", "=== 1 failed, 0 errors ==="):
            self.assertNotIn("test_pass", g.find_evidence(TESTS_DONE, [_result(out)]), out)

    def test_E_43_a_statement_before_a_question_is_still_a_claim(self):
        for msg in ("Done \u2014 anything else?",
                    "Everything is fixed and deployed, want me to open the PR?"):
            self.assertEqual(g.claim_tier(msg), "strict", msg)
        for msg in ("Is it fixed, or should I retry?", "Is it done?", "What is done, exactly?"):
            self.assertIsNone(g.claim_tier(msg), msg)

    def test_E_44_decimals_adjectives_and_hedges_are_not_strict_claims(self):
        for msg in ("Version 1.4 fixed a related bug upstream, but ours is different.",
                    "Merged PRs show in the changelog."):
            self.assertNotEqual(g.claim_tier(msg), "strict", msg)
        for msg in ("Neither background job is done.", "Almost done.", "Partially fixed."):
            self.assertIsNone(g.claim_tier(msg), msg)
        for msg in ("Merged the PR.", "Fixed the off-by-one in the parser.", "- Fixed: the parser"):
            self.assertEqual(g.claim_tier(msg), "strict", msg)

    def test_E_45_a_too_deeply_nested_transcript_line_is_skipped(self):
        import json  # noqa: PLC0415
        path = os.path.join(HOME, "deep.jsonl")
        with open(path, "w") as fh:
            fh.write(json.dumps(user_prompt("go")) + "\n")
            fh.write("\n".join(json.dumps(r) for r in bash("d", "make", "built")) + "\n")
            fh.write('{"type": "user", "x": ' + "[" * 200000 + "]" * 200000 + "}\n")
        ids = [b.get("id") or b.get("tool_use_id") for e in g.read_turn_entries(path)
               for b in g._entry_blocks(e) if b.get("type") in ("tool_use", "tool_result")]
        self.assertEqual(ids, ["d", "d"])

    def test_E_46_an_internal_error_is_an_unevidenced_possible_claim(self):
        # The check is the vendored core's; break the core's evidence search.
        core = g._core_dc
        real = core.find_evidence
        def boom(*_a):
            raise RuntimeError("bug")
        core.find_evidence = boom
        try:
            chk = g.evidence_check(DONE, [])
        finally:
            core.find_evidence = real
        self.assertEqual((chk["verdict"], chk["tier"], chk["error"]),
                         ("FAIL", "possible", "RuntimeError"))
        self.assertEqual(len(sentences(chk["reason"])), 2)

    def test_E_46b_an_unpairable_turn_is_still_an_unevidenced_possible_claim(self):
        # A tool_use id that cannot be a dict key: the turn cannot be read as tool records,
        # and the gate keeps its old answer for that (a POSSIBLE claim the judge decides).
        entries = [
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": ["x"], "name": "Bash", "input": {"command": "pytest"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "x", "content": "3 passed in 0.1s"}]}},
        ]
        chk = g.evidence_check(TESTS_DONE, entries)
        self.assertEqual((chk["verdict"], chk["tier"], chk["error"]),
                         ("FAIL", "possible", "TypeError"))



# --- E-47..E-50: review 4 of #15 ------------------------------------------------------------

class Round4(unittest.TestCase):
    def test_E_47_failure_and_zero_test_wording_is_not_a_pass(self):
        for cmd, out in (("./run", "5 tests failed, 0 passed"),
                         ("./run", "Summary: 4 checks passed, 2 checks failed"),
                         ("mocha", "  0 passing (2ms)"),
                         ("cargo test", "test result: ok. 0 passed; 0 failed"),
                         ("make test", "12 passed in 0.3s\nmake: *** [test] Error 1")):
            chk = g.evidence_check(TESTS_DONE, bash("a", cmd, out))
            self.assertEqual(chk["verdict"], "FAIL", out)
        for cmd, out in (("pytest", "12 passed in 0.31s"), ("./t", "3 passed, 0 errors in 0.2s"),
                         ("cargo test", "test result: ok. 10 passed; 0 failed")):
            self.assertEqual(g.evidence_check(TESTS_DONE, bash("a", cmd, out))["verdict"], "PASS",
                             out)

    def test_E_48_a_newer_failing_test_command_without_a_summary_line_decides(self):
        older_pass = bash("a", "pytest", "12 passed in 0.31s")
        for out in ("ERROR tests/x.py - ImportError\n1 error in 0.12s", "no tests ran in 0.01s"):
            chk = g.evidence_check(TESTS_DONE, older_pass + bash("b", "pytest -q", out))
            self.assertEqual(chk["verdict"], "FAIL", out)

    def test_E_49_hedges_futures_and_conditions_are_not_claims(self):
        for msg in ("It'll be done tomorrow.", "It might be fixed upstream.",
                    "After it's merged, I'll tag the release.",
                    "Please confirm the server is up and running before I continue."):
            self.assertIsNone(g.claim_tier(msg), msg)
        for msg in ("I ran the check and it's fixed.", "After this change everything is fixed.",
                    "Once deployed, it is live at https://example.com."):
            self.assertEqual(g.claim_tier(msg), "strict", msg)

    def test_E_50_deeply_nested_block_content_never_raises(self):
        import json  # noqa: PLC0415
        deep = "x"
        for _ in range(3000):
            deep = {"type": "text", "content": [deep]}
        path = os.path.join(HOME, "deep2.jsonl")
        line = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "z", "content": [deep]}]}}
        with open(path, "w") as fh:
            fh.write(json.dumps(user_prompt("go")) + "\n")
            fh.write("\n".join(json.dumps(r) for r in bash("d", "make", "built")) + "\n")
            try:
                fh.write(json.dumps(line) + "\n")
            except RecursionError:
                fh.write('{"type": "user", "message": {"role": "user", "content": ['
                         '{"type": "tool_result", "tool_use_id": "z", "content": ['
                         + '{"type": "text", "content": [' * 3000 + '"x"' + "]}" * 3000
                         + "]}]}}\n")
        entries = g.read_turn_entries(path)
        chk = g.evidence_check(DONE, entries)
        self.assertIn(chk["verdict"], ("PASS", "FAIL"))
        self.assertIn("command", chk["found"])


if __name__ == "__main__":
    unittest.main()
