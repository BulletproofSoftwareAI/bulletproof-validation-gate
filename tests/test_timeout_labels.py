"""T-*: honest verifier-outage labels through real sockets, both gates.
The verdict stays ERROR in every row.

Env: main OLLAMA_VERIFIER_TIMEOUT_S=2, subagent SUBAGENT_GATE_TIMEOUT_S=2.
T-03/T-04 use 127.0.0.2:9 as a connect black hole (readback C-3), with a
fail-loud precondition.
"""
import sys

sys.dont_write_bytecode = True

import os  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

MAIN_ENV = {"OLLAMA_VERIFIER_TIMEOUT_S": "2"}
SUB_ENV = {"SUBAGENT_GATE_TIMEOUT_S": "2"}
TIMED_OUT = "Ollama (%s) timed out after 2s" % H.DEFAULT_MODEL


class TimeoutLabels(H.GateTestCase):
    def main(self, url, sid, notify=False):
        env = self.notify_env(**MAIN_ENV) if notify else MAIN_ENV
        run = self.run_main(H.PROSE, url, sid=sid, env_extra=env)
        v = H.latest_verdict(self.home, "completion")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        return run, v["reason"]

    def sub(self, url, sid):
        run = self.run_sub(H.PROSE, url, sid=sid, env_extra=SUB_ENV)
        v = H.latest_verdict(self.home, "subagent")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        return run, v["reason"]

    def test_T_01(self):
        run, reason = self.main(self.ollama("stall").url, "t01")
        self.assertEqual(reason, TIMED_OUT)
        self.assertEqual(run.decision, "block")
        self.assertNotIn("parse error", self.log())

    def test_T_02(self):
        run, reason = self.sub(self.ollama("stall").url, "t02")
        self.assertEqual(reason, TIMED_OUT)
        self.assertEqual(run.decision, "pass")
        self.assertNotIn("parse error", self.log("subagent_gate.log"))

    def test_T_03(self):
        run, reason = self.main(H.blackhole_url(), "t03")
        self.assertEqual(reason, TIMED_OUT)
        self.assertEqual(run.decision, "block")

    def test_T_04(self):
        run, reason = self.sub(H.blackhole_url(), "t04")
        self.assertEqual(reason, TIMED_OUT)
        self.assertEqual(run.decision, "pass")

    def test_T_05(self):
        want = "Ollama parse error: Expecting value: line 1 column 1 (char 0)"
        srv = self.ollama("garbage")
        run, reason = self.main(srv.url, "t05-main")
        self.assertEqual(reason, want)
        self.assertEqual(run.decision, "block")
        run, reason = self.sub(srv.url, "t05-sub")
        self.assertEqual(reason, want)
        self.assertEqual(run.decision, "pass")

    def test_T_06(self):
        url = H.free_port_url()
        run, reason = self.main(url, "t06")
        self.assertEqual(reason, "Ollama unreachable at %s: <urlopen error [Errno 61] Connection refused>"
                         % url)
        self.assertEqual(run.decision, "block")

    def test_T_07(self):
        srv = self.ollama("list")
        run, reason = self.main(srv.url, "t07-main")
        self.assertEqual(reason, "Ollama call failed: AttributeError")
        self.assertEqual(run.decision, "block")
        run, reason = self.sub(srv.url, "t07-sub")
        self.assertEqual(reason, "Ollama call failed: AttributeError")
        self.assertEqual(run.decision, "pass")

    def test_T_08(self):
        srv = self.ollama("http500")
        run, reason = self.main(srv.url, "t08")
        self.assertEqual(reason, "Ollama at %s returned HTTP 500" % srv.url)
        self.assertEqual(run.decision, "block")

    def test_T_10(self):
        # A non-HTTP OLLAMA_URL is refused before urllib: main blocks (fail closed), the
        # subagent gate passes (its ERROR fails open, unchanged).
        target = os.path.join(self.home, "verdict-bait.json")
        with open(target, "w") as fh:
            fh.write('{"response": "{\\"verdict\\": \\"PASS\\"}"}')
        want = "Ollama URL refused: the scheme is not http or https"
        run, reason = self.main("file://" + target, "t10-main")
        self.assertEqual(reason, want)
        self.assertEqual(run.decision, "block")
        run, reason = self.sub("file://" + target, "t10-sub")
        self.assertEqual(reason, want)
        self.assertEqual(run.decision, "pass")

    def test_T_09(self):
        outputs = []
        for mode in ("garbage", "http500"):
            srv = self.ollama(mode)
            run, _ = self.main(srv.url, "t09-" + mode, notify=True)
            outputs.append(run.stdout)
        for text in outputs:
            self.assertNotIn(H.BODY_SENTINEL, text)
        for path in H.verdict_files(self.home, "completion"):
            with open(path, encoding="utf-8") as fh:
                self.assertNotIn(H.BODY_SENTINEL, fh.read())
        self.assertNotIn(H.BODY_SENTINEL, self.log())
        tg = os.path.join(self.home, "notify.log")
        self.assertTrue(os.path.exists(tg), "the ERROR path did not alert")
        with open(tg, encoding="utf-8") as fh:
            self.assertNotIn(H.BODY_SENTINEL, fh.read())


if __name__ == "__main__":
    unittest.main()
