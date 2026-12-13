"""P-*: under DEFAULT configuration nothing leaves the machine except the call to the
configured Ollama endpoint. The optional cloud confirmer (`agy` / Gemini) and the
optional notifier never run unless explicitly enabled.

Two independent proofs:
  P-01..P-04  real subprocess runs with a working fake `agy` on PATH (so the default
              command name WOULD resolve) and a fake notifier sitting where a hardened
              install might keep one (`_vendor/notifier.py`). Neither may be invoked.
  P-05..P-08  in-process runs (tests/_inprocess_driver.py) with every process-spawning
              API replaced by a refusing recorder and every socket connect recorded:
              under defaults, zero spawns and connects only to the fake Ollama. P-07/P-08
              enable the opt-ins and show the same recorders DO catch them (non-vacuity).
  P-09        when the confirmer IS enabled, GEMINI_API_KEY and GOOGLE_API_KEY are
              stripped from its environment (no metered-key fallback).
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

DRIVER = os.path.join(H.TESTS_DIR, "_inprocess_driver.py")


class PrivacyDefaults(H.GateTestCase):
    def default_env(self, url, **extra):
        """A from-scratch env with NO opt-ins and NO GEMINI_VERIFIER_CMD override.

        PATH starts with a dir whose `agy` is the fake, so if the gate ever invoked the
        default confirmer command, the fake would record it. The real CLI is never on
        this PATH (/usr/bin:/bin only after the fake dir).
        """
        fakebin = os.path.join(self.home, "fakebin-agy")
        os.makedirs(fakebin, exist_ok=True)
        link = os.path.join(fakebin, "agy")
        if not os.path.lexists(link):
            os.symlink(H.FAKE_AGY, link)
        env = {"HOME": self.home, "PATH": fakebin + ":/usr/bin:/bin", "LANG": "en_US.UTF-8",
               "OLLAMA_URL": url, "FAKE_AGY_MODE": "PASS"}
        env.update(extra)
        for k, v in env.items():
            if "11434" in v or "localhost" in v:
                raise AssertionError("H-01: %s points at the real Ollama" % k)
        return env

    def run_default(self, gate, message, url, sid, **extra):
        env = self.default_env(url, **extra)
        if gate == H.MAIN_GATE:
            payload = H.main_payload(sid, self.transcript(sid), message)
        else:
            tp = self.transcript(sid)
            agent_tp = H.write_transcript(self.home, sid, file_sid=sid + "-agent", sub="-agent")
            payload = H.sub_payload(sid, tp, agent_tp, message)
        return H.run_gate(self.home, self.gov, gate, payload, env, ancestry="plain")

    def assertNothingExternal(self):
        self.assertTrue(os.path.isfile(H.notify_path(self.gov)), "fixture notifier missing")
        self.assertIsNone(H.read_jsonl(self.home, "agy-calls.log"), "the cloud confirmer ran")
        self.assertIsNone(H.read_jsonl(self.home, "notify.log"), "the notifier ran")

    def test_P_01(self):
        srv = self.ollama("FAIL")
        run = self.run_default(H.MAIN_GATE, H.PROSE, srv.url, "p01")
        self.assertJudgedBlock(run, srv)
        self.assertNothingExternal()
        self.assertNotIn("Gemini confirmer", self.log())

    def test_P_02(self):
        # Defaults with no judge anywhere: deterministic-only. The harness transcript has a
        # command and its output, so the claim passes; one log line says the judge is off.
        run = self.run_default(H.MAIN_GATE, H.PROSE, H.free_port_url(), "p02")
        self.assertEqual(run.decision, "pass")
        self.assertIn("deeper check off: no judge backend available", self.log())
        self.assertNothingExternal()

    def test_P_03(self):
        srv = self.ollama("FAIL")
        run = self.run_default(H.SUB_GATE, H.PROSE, srv.url, "p03")
        self.assertJudgedBlock(run, srv)
        self.assertNothingExternal()

    def test_P_04(self):
        # The fake agy answers PASS: had it run, it would have overturned the block.
        srv = self.ollama("FAIL")
        run = self.run_default(H.MAIN_GATE, H.PROSE, srv.url, "p04")
        self.assertEqual(run.decision, "block")
        self.assertNotIn("OVERRIDE", self.log())

    # --- in-process, instrumented -------------------------------------------------

    def drive(self, module, payload, env_extra=None):
        path = os.path.join(self.home, "payload-%s.json" % module)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh)
        report = os.path.join(self.home, "report-%s.json" % module)
        env = self.default_env(self.srv.url, **(env_extra or {}))
        rc, out, err, _ = H.run_process(
            [H.PY, "-s", "-X", "pycache_prefix=" + os.path.join(self.home, "pycache"),
             DRIVER, self.gov, module, path, report], env, self.home)
        self.assertEqual(rc, 0, "driver failed: %s" % err[-600:])
        with open(report, encoding="utf-8") as fh:
            rep = json.load(fh)
        rep["decision"] = json.loads(rep["stdout"]).get("decision", "pass")
        return rep

    def ollama_connects_only(self, rep):
        self.assertTrue(rep["connects"], "no connect recorded at all (instrumentation broken?)")
        for addr in rep["connects"]:
            self.assertEqual(addr, ["127.0.0.1", self.srv.port],
                             "connected somewhere other than the configured Ollama: %r" % (addr,))

    def test_P_05(self):
        self.srv = self.ollama("FAIL")
        sid = "p05"
        rep = self.drive("completion_claim_gate",
                         H.main_payload(sid, self.transcript(sid), H.PROSE))
        self.assertEqual(rep["decision"], "block")
        self.assertEqual(rep["spawns"], [], "a process was started under defaults")
        self.ollama_connects_only(rep)

    def test_P_06(self):
        self.srv = self.ollama("FAIL")
        sid = "p06"
        tp = self.transcript(sid)
        agent_tp = H.write_transcript(self.home, sid, file_sid=sid + "-agent", sub="-agent")
        rep = self.drive("subagent_completion_gate", H.sub_payload(sid, tp, agent_tp, H.PROSE))
        self.assertEqual(rep["decision"], "block")
        self.assertEqual(rep["spawns"], [], "a process was started under defaults")
        self.ollama_connects_only(rep)

    def test_P_07(self):
        # Non-vacuity: opting in to the confirmer IS caught by the same recorder.
        self.srv = self.ollama("FAIL")
        sid = "p07"
        rep = self.drive("completion_claim_gate",
                         H.main_payload(sid, self.transcript(sid), H.PROSE),
                         env_extra={"GEMINI_VERIFIER_CONFIRM": "1"})
        self.assertEqual([s["argv0"] for s in rep["spawns"]], ["agy"])
        self.assertEqual(rep["decision"], "block")  # confirmer unavailable -> local FAIL stands

    def test_P_08(self):
        # Non-vacuity: opting in to the notifier IS caught by the same recorder.
        self.srv = self.ollama("FAIL")
        sid = "p08"
        rep = self.drive("completion_claim_gate",
                         H.main_payload(sid, self.transcript(sid), H.PROSE),
                         env_extra={"VALIDATION_GATE_NOTIFY": H.notify_path(self.gov)})
        self.assertEqual([s["argv0"] for s in rep["spawns"]], ["notifier.py"])
        self.assertEqual(rep["decision"], "block")

    def test_P_09(self):
        # With the confirmer opted in, neither metered-key variable the Gemini tooling
        # reads reaches it; an unrelated variable does (non-vacuity: the env is passed on).
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="p09",
                            env_extra={"GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": "FAIL",
                                       "GEMINI_API_KEY": "fake-not-a-key",
                                       "GOOGLE_API_KEY": "fake-not-a-key",
                                       "FAKE_AGY_ENV_CONTROL": "1"})
        self.assertJudgedBlock(run, srv)
        calls = H.read_jsonl(self.home, "agy-calls.log")
        self.assertIsNotNone(calls, "the opted-in confirmer did not run")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["env_names"], ["FAKE_AGY_ENV_CONTROL"],
                         "a metered API key variable reached the confirmer")


if __name__ == "__main__":
    unittest.main()
