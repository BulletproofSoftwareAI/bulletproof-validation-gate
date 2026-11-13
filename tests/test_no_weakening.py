"""W-*: no-weakening regressions. A change must not weaken real-claim blocking,
FAIL_CLOSED_ON_VERIFIER_ERROR, the subagent fail-open, the own-block check or the existing knobs.
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402


class NoWeakening(H.GateTestCase):
    def test_W_01(self):
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="w01")
        self.assertJudgedBlock(run, srv)
        self.assertIn("COMPLETION-CLAIM GATE refused this turn's done-claim", run.out["reason"])

    def test_W_02(self):
        srv = self.ollama("FAIL")
        run = self.run_main(H.JSON_Q, srv.url, sid="w02", kind="cli")
        self.assertJudgedBlock(run, srv)

    def test_W_03(self):
        srv = self.ollama("FAIL")
        run = self.run_main(H.JSON_PROSE, srv.url, sid="w03")
        self.assertJudgedBlock(run, srv)

    def test_W_04(self):
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE_ENV, srv.url, sid="w04")
        self.assertJudgedBlock(run, srv)

    def test_W_05(self):
        srv = self.ollama("FAIL")
        run = self.run_sub(H.JSON_Q, srv.url, sid="w05")
        self.assertJudgedBlock(run, srv)
        self.assertIn("SUBAGENT COMPLETION GATE refused this report", run.out["reason"])
        self.assertEqual(H.files_containing(self.home, "SKIP_NONINTERACTIVE_JSON"),
                         [], "the subagent gate must never skip")

    def test_W_06(self):
        with open(os.path.join(self.home, "fake-gates.json"), "w") as fh:
            json.dump({"declared": 1, "all_passed": False, "tampered": [],
                       "unmet": [{"gate_id": "g1", "status": "pending", "exit_code": None,
                                  "description": "fixture gate", "command": "true"}]}, fh)
        srv = self.ollama("FAIL")
        run = self.run_main(H.JSON_Q, srv.url, sid="w06")
        self.assertEqual(run.decision, "block")
        self.assertTrue(run.out["reason"].startswith("PRE-REGISTERED GATE NOT MET"), run.out["reason"])
        self.assertEqual(srv.count, 0)
        self.assertEqual(H.verdict_files(self.home, "completion"), [])
        self.assertNotIn("SKIP_NONINTERACTIVE_JSON", self.log())

    def test_W_07(self):
        self.hold_lock()
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="w07")
        H.measured("W-07", run)
        self.assertIn("judge-lock: wait 20s exceeded, proceeding unserialized", self.log())
        self.assertJudgedBlock(run, srv)
        self.assertTrue(20 <= run.wall_s < 35, "wall %.1fs" % run.wall_s)

    def test_W_08(self):
        self.hold_lock()
        srv = self.ollama("FAIL")
        run = self.run_sub(H.PROSE, srv.url, sid="w08")
        H.measured("W-08", run)
        self.assertIn("judge-lock: wait 60s exceeded, proceeding unserialized",
                      self.log("subagent_gate.log"))
        self.assertJudgedBlock(run, srv)
        self.assertTrue(60 <= run.wall_s < 80, "wall %.1fs" % run.wall_s)

    def test_W_09(self):
        url = H.free_port_url()
        main = self.run_main(H.PROSE, url, sid="w09-main")
        self.assertEqual(main.decision, "block")
        self.assertIn("could not verify", main.out["reason"])
        sub = self.run_sub(H.PROSE, url, sid="w09-sub")
        self.assertEqual(sub.decision, "pass")
        self.assertEqual(sub.out, {})
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["verdict"], "ERROR")
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"], "ERROR")

    def test_W_10(self):
        run = self.run_main(H.PROSE, H.free_port_url(), sid="w10",
                            env_extra={"COMPLETION_GATE_FAIL_CLOSED": "0"})
        self.assertEqual(run.decision, "pass")
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["verdict"], "ERROR")

    def test_W_11(self):
        srv = self.ollama("FAIL")
        a = self.run_main(H.PROSE, srv.url, sid="w11-a",
                          env_extra={"GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": "PASS"})
        self.assertEqual(a.decision, "pass")
        self.assertIn("OVERRIDE — local FAIL overturned by Gemini PASS", self.log())
        b = self.run_main(H.PROSE, srv.url, sid="w11-b",
                          env_extra={"GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": "FAIL"})
        self.assertEqual(b.decision, "block")
        self.assertIn("fake agy fail", b.out["reason"])

    def test_W_11b(self):
        """The confirmer's reply goes through the judge's parser (parse_verdict_text): only
        a reply that is one JSON verdict can overturn a local FAIL. A PASS object quoted
        after the real verdict (the claim is in the confirmer's prompt, so its model can
        echo it), or one inside other text, cannot."""
        srv = self.ollama("FAIL")
        for i, mode in enumerate(("FAIL-then-quoted-PASS", "PASS-in-prose")):
            with self.subTest(mode=mode):
                run = self.run_main(H.PROSE, srv.url, sid="w11b-%d" % i,
                                    env_extra={"GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": mode})
                self.assertEqual(run.decision, "block")
                confirmer = H.latest_verdict(self.home, "completion")["confirmer"]
                self.assertEqual(confirmer["verdict"], "ERROR")
                self.assertIn("unparseable output", confirmer["reason"])
        self.assertNotIn("OVERRIDE", self.log())
        self.assertIn("Gemini unavailable — falling back to local FAIL", self.log())
        # Non-vacuity: the confirmer ran both times, and a reply that is one PASS verdict
        # still overturns (W-11).
        self.assertEqual([c["mode"] for c in H.read_jsonl(self.home, "agy-calls.log")],
                         ["FAIL-then-quoted-PASS", "PASS-in-prose"])

    def test_W_12(self):
        srv = self.ollama("FAIL")
        sid_a = "w12-own"
        tp_a = self.transcript(sid_a, extra_records=[H.feedback_record(sid_a, H.OWN_BLOCK_FEEDBACK)])
        a = self.run_main(H.PROSE, srv.url, sid=sid_a, transcript_path=tp_a, stop_hook_active=True)
        self.assertEqual(a.decision, "pass")
        self.assertEqual(srv.count, 0)
        sid_b = "w12-sibling"
        tp_b = self.transcript(sid_b, extra_records=[H.feedback_record(sid_b, H.SIBLING_FEEDBACK)])
        b = self.run_main(H.PROSE, srv.url, sid=sid_b, transcript_path=tp_b, stop_hook_active=True)
        self.assertJudgedBlock(b, srv)

    def test_W_13(self):
        url = H.free_port_url()
        base = {"OLLAMA_VERIFIER_TIMEOUT_S": "2", "COMPLETION_GATE_FAIL_CLOSED": "1"}
        a = self.run_main(H.PROSE, url, sid="w13-a", env_extra=dict(base))
        self.assertEqual(a.decision, "block")
        b = self.run_main(H.PROSE, url, sid="w13-b",
                          env_extra=dict(base, COMPLETION_GATE_SKIP_HEADLESS="1"))
        self.assertEqual(b.decision, "pass")
        c = self.run_main(H.PROSE, url, sid="w13-c",
                          env_extra=dict(base, COMPLETION_GATE_SKIP_HEADLESS="0"))
        self.assertEqual(c.decision, "block")

    def test_W_13b(self):
        """Every pass-through caused by a switch leaves an audit line in that gate's log.
        The switches themselves are documented design (SECURITY.md); a gate that was
        switched off must not look, in its log, like a gate that never ran."""
        srv = self.ollama("FAIL")
        cases = (
            (self.run_main, "completion_gate.log", "COMPLETION_GATE_SKIP_HEADLESS"),
            (self.run_main, "completion_gate.log", "VALIDATION_GATE_IN_JUDGE"),
            (self.run_sub, "subagent_gate.log", "VALIDATION_GATE_IN_JUDGE"),
            (self.run_sub, "subagent_gate.log", "SUBAGENT_GATE_DISABLED"),
        )
        for i, (run_gate, log_name, switch) in enumerate(cases):
            with self.subTest(gate=run_gate.__name__, switch=switch):
                before = self.log(log_name)
                self.assertNotIn(switch, before)
                run = run_gate(H.PROSE, srv.url, sid="w13b-%d" % i, env_extra={switch: "1"})
                self.assertEqual(run.decision, "pass")
                added = self.log(log_name)[len(before):]
                self.assertRegex(added, r"(?m)^\[[^\]]+\] pass-through: %s=1 .*not judged" % switch)
                try:
                    os.unlink(H.log_path(self.home, log_name))  # the next case starts clean
                except OSError:
                    pass
        self.assertEqual(srv.count, 0)
        # Non-vacuity: with no switch set the claim is judged and no such line is written.
        self.assertEqual(self.run_main(H.PROSE, srv.url, sid="w13b-n").decision, "block")
        self.assertEqual(self.run_sub(H.PROSE, srv.url, sid="w13b-s").decision, "block")
        self.assertNotIn("pass-through:", self.log() + self.log("subagent_gate.log"))


class NoWeakeningFallback(H.GateTestCase):
    GOV_MAIN = False

    def test_W_14(self):
        srv = self.ollama("FAIL")
        self.assertFalse(os.path.exists(os.path.join(self.gov, H.MAIN_GATE)))
        run = self.run_sub(H.PROSE, srv.url, sid="w14")
        self.assertJudgedBlock(run, srv)
        self.assertIn("judge-lock: helpers unavailable (import failed), proceeding unserialized",
                      self.log("subagent_gate.log"))


if __name__ == "__main__":
    unittest.main()
