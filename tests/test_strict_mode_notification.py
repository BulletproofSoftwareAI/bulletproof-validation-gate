"""N-*: when the verifier cannot produce a verdict, the notification must describe what
the gate actually did (regression for 0.1.x fix 9f6946c).

The 0.1.x bug: the outage notification always said the gate "let the turn through",
even when strict mode blocked the turn microseconds later -- the one out-of-band record
of a block described the opposite outcome. Since 0.2.0 the gate fails CLOSED by default
(COMPLETION_GATE_FAIL_CLOSED, formerly VALIDATION_GATE_STRICT); these tests run both
modes with the notifier opted in, against an unreachable verifier.

Run:  python3 -m unittest tests/test_strict_mode_notification.py -v   (from the repo root,
      or `python3 -m unittest discover -s tests`)
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402


class StrictModeNotification(H.GateTestCase):
    def run_outage(self, fail_closed, sid):
        extra = self.notify_env()
        if fail_closed is not None:
            extra["COMPLETION_GATE_FAIL_CLOSED"] = "1" if fail_closed else "0"
        run = self.run_main(H.PROSE, H.free_port_url(), sid=sid, env_extra=extra)
        notes = H.read_jsonl(self.home, "notify.log")
        self.assertIsNotNone(notes, "the gate must notify when the verifier is unavailable")
        return run, notes[-1]

    def test_N_01(self):
        """Default (fail closed): blocks, and the notification says it BLOCKED."""
        run, note = self.run_outage(None, "n01")
        self.assertEqual(run.decision, "block")
        self.assertEqual(note["subject"], "Completion claim gate: VERIFIER DOWN")
        self.assertIn("Verifier unavailable — failing CLOSED", self.log())

    def test_N_02(self):
        """Fail open: passes, and is logged and notified as a pass-through, never silently."""
        run, note = self.run_outage(False, "n02")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(note["subject"], "Completion claim gate: VERIFIER DOWN")
        self.assertIn("COMPLETION_GATE_FAIL_CLOSED=0, passing through", self.log())

    def test_N_03(self):
        """The property the 0.1.x finding violated, checked on the notification BODY."""
        for fail_closed in (True, False):
            body_file = os.path.join(self.home, "body-%s.txt" % fail_closed)
            script = os.path.join(self.home, "notify-body-%s.sh" % fail_closed)
            with open(script, "w", encoding="utf-8") as fh:
                fh.write('#!/bin/sh\nprintf "%%s\\n" "$3" > "%s"\n' % body_file)
            os.chmod(script, 0o755)
            run = self.run_main(H.PROSE, H.free_port_url(), sid="n03-%s" % fail_closed,
                                env_extra={"VALIDATION_GATE_NOTIFY": script,
                                           "COMPLETION_GATE_FAIL_CLOSED":
                                               "1" if fail_closed else "0"})
            with open(body_file, encoding="utf-8") as fh:
                body = fh.read()
            blocked = run.decision == "block"
            self.assertEqual(blocked, fail_closed)
            self.assertEqual("BLOCKED" in body, blocked, "body: %s" % body)
            self.assertEqual("let the turn through" in body, not blocked, "body: %s" % body)
            self.assertNotIn(H.BODY_SENTINEL, json.dumps(run.out))


if __name__ == "__main__":
    unittest.main()
