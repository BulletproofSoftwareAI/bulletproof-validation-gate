"""O-*: the fail-closed block message tells the verifier-outage cases apart and says
what to do, through real sockets against a stub Ollama on a free 127.0.0.1 port.

  O-01  connection refused          -> Ollama not running: install hint + `ollama serve`
  O-02  HTTP 404 "model not found"  -> model not pulled: `ollama pull <configured model>`
  O-03  HTTP 500, and a 404 for an unknown path -> other error: generic check, no
        install or pull advice
  O-04  the subagent gate (SUBAGENT_GATE_FAIL_CLOSED=1) gives the same pull hint and
        names its own model setting

Every main-gate block names the URL and model settings and the opt-out
COMPLETION_GATE_FAIL_CLOSED=0. The verdict stays ERROR in every row, and the
response body is never echoed (BODY_SENTINEL).
"""
import sys

sys.dont_write_bytecode = True

import unittest  # noqa: E402

import _harness as H  # noqa: E402

SETTINGS = ("OLLAMA_URL", "OLLAMA_VERIFIER_MODEL", "validation-gate/config.json",
            "COMPLETION_GATE_FAIL_CLOSED=0")
INSTALL_HINT = "https://ollama.com"
SERVE_HINT = "ollama serve"
PULL_HINT = "ollama pull %s" % H.DEFAULT_MODEL
GENERIC_HINT = "Check with: ollama ps"


class OutageHints(H.GateTestCase):
    def main_block(self, url, sid):
        run = self.run_main(H.PROSE, url, sid=sid)
        self.assertEqual(run.decision, "block")
        v = H.latest_verdict(self.home, "completion")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        text = run.out["reason"]
        self.assertIn("could not verify", text)
        for name in SETTINGS:
            self.assertIn(name, text, "the block message does not name %s" % name)
        self.assertIn("(now %s)" % url, text, "the block message does not show the URL in use")
        self.assertNotIn(H.BODY_SENTINEL, run.stdout)
        return text, v

    def test_O_01(self):
        url = H.free_port_url()
        text, v = self.main_block(url, "o01")
        self.assertEqual(v.get("error_kind"), "not_running")
        self.assertIn("Ollama is not running at %s" % url, text)
        self.assertIn(INSTALL_HINT, text)
        self.assertIn(SERVE_HINT, text)
        self.assertNotIn("is not pulled", text)
        self.assertNotIn(GENERIC_HINT, text)

    def test_O_02(self):
        srv = self.ollama("http404model")
        text, v = self.main_block(srv.url, "o02")
        self.assertEqual(srv.count, 1)
        self.assertEqual(v.get("error_kind"), "model_missing")
        self.assertEqual(v["reason"], "Ollama at %s has no model %s (HTTP 404: model not found)"
                         % (srv.url, H.DEFAULT_MODEL))
        self.assertIn("the model %s is not pulled" % H.DEFAULT_MODEL, text)
        self.assertIn(PULL_HINT, text)
        self.assertNotIn(SERVE_HINT, text)
        self.assertNotIn("unreachable", text)
        self.assertNotIn(GENERIC_HINT, text)

    def test_O_03(self):
        for mode in ("http500", "http404path"):
            srv = self.ollama(mode)
            text, v = self.main_block(srv.url, "o03-" + mode)
            self.assertEqual(srv.count, 1, mode)
            self.assertEqual(v.get("error_kind"), "other", mode)
            self.assertIn(GENERIC_HINT, text, mode)
            self.assertNotIn(SERVE_HINT, text, mode)
            self.assertNotIn(PULL_HINT, text, mode)
            self.assertNotIn("is not pulled", text, mode)
            self.assertNotIn("is not running", text, mode)

    def test_O_04(self):
        srv = self.ollama("http404model")
        run = self.run_sub(H.PROSE, srv.url, sid="o04",
                           env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
        self.assertEqual(run.decision, "block")
        v = H.latest_verdict(self.home, "subagent")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        self.assertEqual(v.get("error_kind"), "model_missing")
        text = run.out["reason"]
        self.assertIn("SUBAGENT COMPLETION GATE could not verify this report", text)
        self.assertIn(PULL_HINT, text)
        self.assertIn("SUBAGENT_GATE_MODEL (now %s)" % H.DEFAULT_MODEL, text)
        self.assertNotIn(H.BODY_SENTINEL, run.stdout)


if __name__ == "__main__":
    unittest.main()
