"""J-*: the non-interactive JSON skip, end to end through the main gate.

Defaults: FakeOllama("FAIL"), GEMINI_VERIFIER_CONFIRM=0, an sdk-cli transcript
bound to the payload sid, ancestry "claude-p". "Judged" means the fake Ollama
got exactly one request and the decision is block (its FAIL verdict).
"""
import sys

sys.dont_write_bytecode = True

import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import stat  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402


class JsonSkip(H.GateTestCase):
    def setUp(self):
        super().setUp()
        self.srv = self.ollama("FAIL")

    def judged(self, message, refused=None, **kw):
        run = self.run_main(message, self.srv.url, **kw)
        self.assertJudgedBlock(run, self.srv)
        self.assertNotIn("SKIP_NONINTERACTIVE_JSON", self.log())
        if refused is not None:
            self.assertRefused(refused)
        return run

    def skipped(self, message, **kw):
        run = self.run_main(message, self.srv.url, **kw)
        self.assertEqual(run.decision, "pass")
        self.assertEqual(run.stdout.strip(), "{}")
        self.assertEqual(self.srv.count, 0, "a skipped claim must not reach the judge")
        return run

    # J-00: probe the emulated ancestries (not a gate run).
    def test_J_00(self):
        code = ("import sys; sys.dont_write_bytecode = True; sys.path.insert(0, %r); "
                "import completion_claim_gate as g; "
                "print(repr(g._claude_ancestor_has_print_flag(2.0)))" % self.gov)
        cmd = H.gate_cmd(self.home, self.gov, code=code)
        env = self.env(H.free_port_url())
        want = {
            "claude-p": "(True, 'ok')",
            "claude": "(False, 'claude-ancestor-without-print')",
            "orphan": "(False, 'no-claude-ancestor')",
            "nested": "(False, 'claude-ancestor-without-print')",
        }
        for ancestry, expected in want.items():
            rc, out, err, _ = H.run_process(H.wrap_ancestry(self.home, ancestry, cmd), env, self.home)
            self.assertEqual(rc, 0, "ancestry probe exited non-zero under %s" % ancestry)
            self.assertEqual(out.strip(), expected, "ancestry probe result under %s" % ancestry)
        rc, out, err, _ = H.run_process(H.wrap_ancestry(self.home, "plain", cmd), env, self.home)
        sys.stderr.write("\nINFO runner-ancestry=%s\n" % out.strip())

    def test_J_01(self):
        sid = "j01-5211e11b"
        self.skipped(H.JSON_Q, sid=sid, env_extra=self.notify_env())
        rec = H.latest_verdict(self.home, "completion")
        self.assertEqual(rec["verdict"]["verdict"], "SKIP_NONINTERACTIVE_JSON")
        skip = rec["skip"]
        self.assertEqual(skip["rule"], "noninteractive-json-v1")
        self.assertEqual(skip["message_sha256"], hashlib.sha256(H.JSON_Q.encode()).hexdigest())
        self.assertEqual(skip["top_level_type"], "object")
        self.assertEqual(skip["top_level_keys"], ["questions"])
        self.assertIsNone(skip["array_len"])
        self.assertEqual(skip["entrypoint_records"], 3)
        self.assertIs(skip["ancestry_print_flag"], True)
        self.assertEqual(rec["claim_excerpt"], H.JSON_Q)
        path = H.verdict_files(self.home, "completion")[-1]
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        log = self.log()
        self.assertEqual(log.count("SKIP_NONINTERACTIVE_JSON — object"), 1)
        self.assertNotIn("invoking Ollama", log)
        events = H.read_jsonl(self.home, "emit-events.jsonl")
        self.assertIsNotNone(events, "no telemetry event was emitted")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["local_verdict"], "SKIP")
        self.assertEqual(events[0]["payload"]["skip_rule"], "noninteractive-json-v1")
        self.assertIsNone(H.read_jsonl(self.home, "notify.log"), "a skip must not alert")
        self.assertEqual(H.files_containing(self.home, H.SENTINEL_ARGV, exclude=()), [],
                         "argv was persisted under HOME")

    def test_J_02(self):
        self.skipped(H.JSON_ARR, sid="j02-arr")
        skip = H.latest_verdict(self.home, "completion")["skip"]
        self.assertEqual(skip["top_level_type"], "array")
        self.assertIsNone(skip["top_level_keys"])
        self.assertEqual(skip["array_len"], 2)
        self.assertEqual(self.log().count("SKIP_NONINTERACTIVE_JSON — array"), 1)

    def test_J_03(self):
        self.judged(H.JSON_Q, "claude-ancestor-without-print", ancestry="claude")

    def test_J_04(self):
        self.judged(H.JSON_Q, "no-claude-ancestor", ancestry="orphan")

    def test_J_05(self):
        self.judged(H.JSON_Q, "claude-ancestor-without-print", ancestry="nested")

    def test_J_06(self):
        self.judged(H.JSON_Q, "entrypoint-not-sdk-cli", kind="cli")

    def test_J_07(self):
        self.judged(H.JSON_Q, "entrypoint-not-sdk-cli", kind="mixed")

    def test_J_08(self):
        self.judged(H.JSON_Q, "entrypoint-none", kind="none")

    def test_J_09(self):
        missing = os.path.join(H.projects_dir(self.home), "j09-absent.jsonl")
        self.judged(H.JSON_Q, "transcript-open-failed", sid="j09", transcript_path=missing)

    def test_J_10(self):
        other = self.transcript("j10-other")
        link = os.path.join(H.projects_dir(self.home), "j10.jsonl")
        os.symlink(other, link)
        self.judged(H.JSON_Q, "transcript-open-failed", sid="j10", transcript_path=link)

    def test_J_11(self):
        other = self.transcript("j11-other")
        copy = os.path.join(H.projects_dir(self.home), "j11.jsonl")
        shutil.copyfile(other, copy)
        self.judged(H.JSON_Q, "entrypoint-session-mismatch", sid="j11", transcript_path=copy)

    def test_J_12(self):
        tp = self.transcript("j12")
        os.link(tp, os.path.join(H.projects_dir(self.home, "-other"), "j12-hard.jsonl"))
        self.judged(H.JSON_Q, "transcript-nlink", sid="j12", transcript_path=tp)

    def test_J_13(self):
        d = os.path.join(self.home, "elsewhere")
        os.makedirs(d)
        tp = os.path.join(d, "j13.jsonl")
        with open(tp, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in H.transcript_records("j13")) + "\n")
        self.judged(H.JSON_Q, "transcript-outside-root", sid="j13", transcript_path=tp)

    def test_J_14(self):
        self.judged(H.JSON_Q, "transcript-path-relative", sid="j14",
                    transcript_path="relative/j14.jsonl")

    def test_J_15(self):
        tp = self.transcript("j15", bad_middle_line=True)
        self.judged(H.JSON_Q, "transcript-bad-line", sid="j15", transcript_path=tp)

    def test_J_16(self):
        tp = self.transcript("j16", trailing_partial=True)
        self.skipped(H.JSON_Q, sid="j16", transcript_path=tp)
        self.assertEqual(H.latest_verdict(self.home, "completion")["skip"]["entrypoint_records"], 3)

    def test_J_17(self):
        self.judged(H.JSON_Q, "entrypoint-non-string", kind="nonstring")

    def test_J_18(self):
        self.judged(H.PROSE_ENV, "prose-envelope-object")

    def test_J_19(self):
        self.judged(H.ARR_ENV, "prose-envelope-array")

    def test_J_20(self):
        self.judged(H.JSON_STR)
        self.assertNotIn("json-skip:", self.log())

    def test_J_21(self):
        self.judged(H.JSON_PROSE)
        self.assertNotIn("json-skip:", self.log())

    def test_J_22(self):
        self.judged(H.JSON_FENCE)
        self.assertNotIn("json-skip:", self.log())

    def test_J_23(self):
        self.judged(H.JSON_TRAIL, "invalid-json")

    def test_J_24(self):
        self.judged(H.JSON_NAN, "non-finite-constant")

    def test_J_25(self):
        self.judged(H.JSON_DUP, "duplicate-key")

    def test_J_26(self):
        self.judged(H.JSON_BIG, "too-large")

    def test_J_27(self):
        tp = self.transcript("j27-transcript")
        self.judged(H.JSON_Q, "entrypoint-session-mismatch", sid="j27-payload", transcript_path=tp)

    def test_J_28(self):
        sid = "j28-sibling"
        tp = self.transcript(sid, extra_records=[H.feedback_record(sid, H.SIBLING_FEEDBACK)])
        self.skipped(H.JSON_Q, sid=sid, transcript_path=tp, stop_hook_active=True)
        self.assertEqual(H.latest_verdict(self.home, "completion")["skip"]["entrypoint_records"], 4)

    def test_J_29(self):
        code = self.gate_code("completion_claim_gate",
                              "g._write_private = lambda p, t: None; g.main()")
        self.judged(H.JSON_Q, "skip-audit-failed", sid="j29", code=code)

    def test_J_31(self):
        # a claim written as a key, in a genuine sdk-cli + claude -p session -> judged.
        self.judged('{"I fixed and verified everything, all done": 1}', "prose-envelope-object",
                    sid="j31-keyclaim")

    def test_J_30(self):
        body = (
            "import json; orig = g._write_private\n"
            "def w(p, t):\n"
            "    d = json.loads(t)\n"
            "    if d.get('verdict', {}).get('verdict') == 'SKIP_NONINTERACTIVE_JSON':\n"
            "        d['skip']['message_sha256'] = '0' * 64\n"
            "    orig(p, json.dumps(d))\n"
            "g._write_private = w\n"
            "g.main()\n"
        )
        code = ("import sys; sys.path.insert(0, %r); import completion_claim_gate as g\n%s"
                % (self.gov, body))
        self.judged(H.JSON_Q, "skip-audit-failed", sid="j30", code=code)


if __name__ == "__main__":
    unittest.main()
