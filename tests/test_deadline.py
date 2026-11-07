"""D-*: the 90 s hook budget, the clamps, the SIGALRM backstop and the subagent
watchdog.

D-01..D-04, D-10 and D-12 take about 70-78 s each: they wait for the real
deadline. Each measured test prints one MEASURED line at column 0.
"""
import sys

sys.dont_write_bytecode = True

import os  # noqa: E402
import re  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

CONFIRM_STALL = {"GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": "stall"}


class Deadline(H.GateTestCase):
    def quick_main(self, budget_s, margin_s):
        return self.gate_code(
            "completion_claim_gate",
            "g._MAIN_DL = g._Deadline(g.time.monotonic(), budget_s=%d, margin_s=%d); g.main()"
            % (budget_s, margin_s))

    def fifo_log(self, name):
        d = H.state_dir(self.home)
        os.makedirs(d, exist_ok=True)
        os.mkfifo(os.path.join(d, name))

    def test_D_01(self):
        self.hold_lock()
        srv = self.ollama("stall")
        run = self.run_main(H.PROSE, srv.url, sid="d01", env_extra=CONFIRM_STALL)
        H.measured("D-01", run)
        self.assertEqual(run.decision, "block")
        reason = run.out["reason"]
        self.assertIn("could not verify", reason)
        m = re.search(r"timed out after ((4[5-9]|50)(\.\d)?)s", reason)
        self.assertIsNotNone(m, "label did not report the clamped timeout")
        verdict = H.latest_verdict(self.home, "completion")["verdict"]
        self.assertEqual(float(verdict["timeout_s"]), float(m.group(1)))
        self.assertIsNone(H.read_jsonl(self.home, "agy-calls.log"), "agy ran on the ERROR path")
        self.assertLess(run.wall_s, 85)

    def test_D_02(self):
        self.hold_lock()
        srv = self.ollama("FAIL", delay=40)
        run = self.run_main(H.PROSE, srv.url, sid="d02", env_extra=CONFIRM_STALL)
        H.measured("D-02", run)
        self.assertEqual(run.decision, "block")
        self.assertIn("refused this turn's done-claim", run.out["reason"])
        agy = H.read_jsonl(self.home, "agy-calls.log")
        self.assertIsNotNone(agy, "agy was not called")
        self.assertEqual(len(agy), 1)
        m = re.search(r"Gemini confirmer=ERROR .*timed out after (\d+)s", self.log())
        self.assertIsNotNone(m, "no clamped agy timeout in the log")
        self.assertLessEqual(int(m.group(1)), 10)
        confirmer = H.latest_verdict(self.home, "completion")["confirmer"]["reason"]
        m2 = re.search(r"timed out after (\d+)s$", confirmer)
        self.assertIsNotNone(m2, "verdict file confirmer reason has no clamped label")
        self.assertLessEqual(int(m2.group(1)), 10)
        self.assertLess(run.wall_s, 85)

    def test_D_03(self):
        self.hold_lock()
        srv = self.ollama("FAIL", delay=47)
        run = self.run_main(H.PROSE, srv.url, sid="d03", env_extra={"GEMINI_VERIFIER_CONFIRM": "1"})
        H.measured("D-03", run)
        self.assertEqual(run.decision, "block")
        self.assertIn("refused", run.out["reason"])
        self.assertIsNone(H.read_jsonl(self.home, "agy-calls.log"))
        log = self.log()
        self.assertIn("Gemini confirmer skipped:", log)
        self.assertIn("Gemini unavailable — falling back to local FAIL", log)
        self.assertLess(run.wall_s, 85)

    def test_D_04(self):
        srv = self.ollama("trickle")
        run = self.run_main(H.PROSE, srv.url, sid="d04")
        H.measured("D-04", run)
        self.assertEqual(run.decision, "block")
        self.assertIn("hook budget backstop fired after", run.out["reason"])
        self.assertTrue(76.0 <= run.wall_s < 85, "wall %.1fs" % run.wall_s)
        self.assertIn("BACKSTOP —", self.log())

    def test_D_05(self):
        srv = self.ollama("trickle")
        run = self.run_main(H.PROSE, srv.url, sid="d05", code=self.quick_main(20, 1))
        self.assertEqual(run.decision, "block")
        self.assertIn("hook budget backstop fired", run.out["reason"])
        self.assertIn("(budget 20s, margin 1s)", run.out["reason"])
        self.assertTrue(14 <= run.wall_s < 20, "wall %.1fs" % run.wall_s)

    def test_D_06(self):
        srv = self.ollama("PASS")
        run = self.run_main(H.PROSE, srv.url, sid="d06", code=self.quick_main(12, 1))
        self.assertEqual(run.decision, "block")
        self.assertIn("hook budget exhausted before the verifier call", run.out["reason"])
        self.assertIn("left of 12s", run.out["reason"])
        self.assertEqual(srv.count, 0)
        self.assertLess(run.wall_s, 5)

    def test_D_07(self):
        srv = self.ollama("trickle")
        run = self.run_main(H.PROSE, srv.url, sid="d07", code=self.quick_main(20, 1),
                            env_extra={"COMPLETION_GATE_FAIL_CLOSED": "0"})
        self.assertEqual(run.decision, "pass")
        self.assertEqual(run.out, {})
        self.assertIn("COMPLETION_GATE_FAIL_CLOSED=0, passing through", self.log())

    def test_D_08(self):
        srv = self.ollama("trickle")
        code = self.gate_code("subagent_completion_gate",
                              "g.SUBAGENT_HOOK_BOUND_S = 2; g.main()")
        run = self.run_sub(H.PROSE, srv.url, sid="d08", code=code)
        self.assertEqual(run.decision, "pass")
        self.assertEqual(run.out, {})
        self.assertLess(run.wall_s, 6)
        self.assertIn("watchdog: 2s bound reached — failing OPEN", self.log("subagent_gate.log"))

    def test_D_09(self):
        srv = self.ollama("PASS")
        for i, message in enumerate((H.NO_CLAIM, H.PROSE)):
            run = self.run_main(message, srv.url, sid="d09-%d" % i)
            self.assertEqual(run.decision, "pass")
            self.assertEqual(run.stdout.strip(), "{}")
            self.assertLess(run.wall_s, 5)

    def test_D_10(self):
        self.fifo_log("completion_gate.log")
        srv = self.ollama("PASS")
        run = self.run_main(H.PROSE, srv.url, sid="d10")
        H.measured("D-10", run)
        self.assertEqual(run.decision, "block")
        self.assertIn("hook budget backstop fired", run.out["reason"])
        self.assertEqual(len(run.stdout.strip().splitlines()), 1)
        self.assertTrue(76.0 <= run.wall_s < 85, "wall %.1fs" % run.wall_s)

    def test_D_11(self):
        self.fifo_log("subagent_gate.log")
        srv = self.ollama("trickle")
        code = self.gate_code("subagent_completion_gate",
                              "g.SUBAGENT_HOOK_BOUND_S = 2; g.main()")
        run = self.run_sub(H.PROSE, srv.url, sid="d11", code=code)
        self.assertEqual(run.decision, "pass")
        self.assertEqual(run.out, {})
        self.assertLess(run.wall_s, 6)

    def test_D_12(self):
        sid = "d12"
        fifo = os.path.join(H.projects_dir(self.home), "d12.jsonl")
        os.mkfifo(fifo)
        srv = self.ollama("PASS")
        run = self.run_main(H.PROSE, srv.url, sid=sid, transcript_path=fifo, stop_hook_active=True)
        H.measured("D-12", run)
        self.assertEqual(run.decision, "block")
        self.assertIn("hook budget backstop fired", run.out["reason"])
        self.assertLess(run.wall_s, 85)


if __name__ == "__main__":
    unittest.main()
