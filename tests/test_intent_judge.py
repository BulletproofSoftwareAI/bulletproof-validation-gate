"""I-*: the intent-and-accuracy judge (intent_judge.py), log-only (shadow) mode.

In-process tests import the gate and intent_judge from a temp gov dir under a temp
HOME (as test_unit_helpers does). tearDownModule puts sys.modules back, so other test
modules that import completion_claim_gate from their own gov copy are not affected.
Hook tests run intent_judge.py as a child process against the harness's FakeOllama.
"""
import sys

sys.dont_write_bytecode = True

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import _harness as H  # noqa: E402

INTENT = "intent_judge.py"
MODS = ("completion_claim_gate", "intent_judge", "stop_chain")

ij = None
HOME = None
GOV = None
_SAVED = {}
_OLD_ENV = {}


def setUpModule():
    global ij, HOME, GOV
    for name in list(MODS) + H.core_modules():
        if name in sys.modules:
            _SAVED[name] = sys.modules.pop(name)
    HOME = H.make_home()
    for k in ("HOME", "OLLAMA_URL", "VALIDATION_GATE_JUDGE"):
        _OLD_ENV[k] = os.environ.get(k)
    H.scrub_process_env()
    os.environ["HOME"] = HOME
    os.environ["OLLAMA_URL"] = H.free_port_url()
    os.environ["VALIDATION_GATE_JUDGE"] = "ollama"
    GOV = H.build_gov_dir(HOME)
    shutil.copyfile(os.path.join(H.GATES_DIR, INTENT), os.path.join(GOV, INTENT))
    sys.path.insert(0, GOV)
    import intent_judge as mod  # noqa: PLC0415
    if os.path.dirname(os.path.abspath(mod.__file__)) != GOV:
        raise AssertionError("imported the wrong intent_judge (not the temp gov copy)")
    if os.path.dirname(os.path.abspath(mod.cg.__file__)) != GOV:
        raise AssertionError("intent_judge imported the wrong completion_claim_gate")
    ij = mod


def tearDownModule():
    for name in list(MODS) + H.core_modules():
        sys.modules.pop(name, None)
    sys.modules.update(_SAVED)
    if GOV in sys.path:
        sys.path.remove(GOV)
    for k, v in _OLD_ENV.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    shutil.rmtree(HOME, True)


# --- transcript builders -------------------------------------------------------------------

def prompt(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def use(tid, name, **inp):
    return {"type": "assistant", "message": {"role": "assistant",
            "content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]}}


def result(tid, content, is_error=False):
    return {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tid, "content": content, "is_error": is_error}]}}


def say(text):
    return {"type": "assistant", "message": {"role": "assistant",
            "content": [{"type": "text", "text": text}]}}


def feedback(text):
    return {"type": "user", "isMeta": True, "message": {"role": "user", "content": "Stop hook feedback:\n" + text}}


OWNER_ONLY = 0o600
GROUP_WRITABLE = 0o620


def set_mode(path, mode):
    """chmod a temp fixture (as test_config.write_config does, the mode is a parameter)."""
    os.chmod(path, mode)


def write_jsonl(path, entries):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        for e in entries:
            fh.write(json.dumps(e) + "\n")
    return path


def c1(text="it works", kind="completed", hedged=False, keywords=("pytest",), verdict="supported",
       evidence=""):
    return {"text": text, "kind": kind, "verdict": "hedged" if hedged else verdict,
            "evidence": evidence, "why": "x", "keywords": list(keywords)}


def v(cid, verdict, evidence=""):
    return {"id": cid, "verdict": verdict, "evidence": evidence}


def both(claims, verdicts=(), takeaway="the work is finished", hedges_visible=True):
    """The judge's one JSON reply. `verdicts` (by id C1, C2, ...) override the claims' own."""
    claims = [dict(c) for c in claims]
    for vv in verdicts:
        i = int(vv["id"][1:]) - 1
        if 0 <= i < len(claims):
            claims[i].update(verdict=vv["verdict"], evidence=vv["evidence"])
    return json.dumps({"takeaway": takeaway, "hedges_visible": hedges_visible, "claims": claims})


def stub_judge(claims, verdicts=(), **kw):
    """A raw judge returning one fixed reply; records each prompt."""
    text = both(claims, verdicts, **kw)
    calls = []

    def judge(prompt_text):
        calls.append(prompt_text)
        return {"ok": True, "text": text, "backend": "stub", "model": "stub", "latency_ms": 1,
                "prompt_tokens": 100}
    judge.calls = calls
    return judge


SESSION = [
    prompt("fix the parser"),
    use("a1", "Bash", command="pytest -q"),
    result("a1", "Exit code 1\n1 failed, 3 passed", is_error=True),
    say("first try"),
    prompt("try again"),
    use("b1", "Edit", file_path="/repo/parser.py", old_string="x", new_string="y"),
    result("b1", "The file /repo/parser.py has been updated."),
    {"type": "assistant", "isSidechain": True, "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "s1", "name": "Bash", "input": {"command": "echo sidechain-only"}}]}},
    {"type": "api-request-blob", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "z1", "name": "Bash", "input": {"command": "echo dup"}}]}},
    use("b2", "Bash", command="pytest -q"),
    result("b2", "4 passed in 0.12s"),
    say("All done: the parser is fixed."),
    feedback("COMPLETION-CLAIM GATE refused this turn's done-claim"),
    use("b3", "Bash", command="git push origin feat"),
    say("Fixed: the parser bug is fixed and all tests pass."),
]


class Transcript(unittest.TestCase):
    def test_I_01_turn_boundary_and_sources(self):
        chain = ij.main_chain(SESSION)
        earlier, turn = ij.current_turn(chain)
        self.assertEqual(ij._prompt_text(earlier[-1]), "try again", "hook feedback is not a new turn")
        self.assertEqual([c["name"] for c in ij.tool_calls(turn)], ["Edit", "Bash", "Bash"],
                         "sidechain and api-request-blob calls are excluded")
        src = ij.evidence_sources(turn, earlier, "try again")
        tags = [it["tag"] for it in src["items"]]
        self.assertEqual(tags, ["T1", "T2", "T3", "E1", "REQUEST"])
        heads = {it["tag"]: it["head"] for it in src["items"]}
        self.assertEqual(heads["T2"], "Bash: pytest -q -> ok")
        self.assertEqual(heads["T3"], "Bash: git push origin feat -> no result recorded")
        self.assertEqual(heads["E1"], "Bash: pytest -q -> ERROR exit=1")
        self.assertEqual((src["n_tools"], src["n_errors"], src["risky"], src["errors"]), (3, 0, True, []))
        self.assertEqual(ij.final_text(turn), "Fixed: the parser bug is fixed and all tests pass.")

    def test_I_02_failed_calls_always_reach_pass_2(self):
        turn = []
        for i in range(10):
            turn += [use("x%d" % i, "Bash", command="make t%d" % i),
                     result("x%d" % i, "Exit code 2\nboom %d" % i, is_error=True)]
        src = ij.evidence_sources(turn)
        self.assertEqual(len(src["errors"]), ij.ERRORS_MAX)
        self.assertIn("[T1] Bash: make t0 -> ERROR exit=2", src["errors"][0])

    def test_I_03_split_turns_and_live_block(self):
        turns = ij.split_turns(ij.main_chain(SESSION))
        self.assertEqual(len(turns), 2)
        self.assertFalse(ij._live_blocked(turns[0][1]))
        self.assertTrue(ij._live_blocked(turns[1][1]))


class Parse(unittest.TestCase):
    def test_I_04_tolerant_shapes(self):
        txt = "<think>hm</think>```json\n" + both([c1(kind="weird")]) + "\n```"
        r = ij.parse_intent_result(txt)
        self.assertEqual([c["kind"] for c in r["claims"]], ["fact"])
        r = ij.parse_intent_result("Here you go: " + both([], hedges_visible="false") + " thanks")
        self.assertEqual((r["claims"], r["hedges_visible"]), ([], False))

    def test_I_05_refuses_broken_replies(self):
        for bad in ("no json here", "[1, 2]", json.dumps({"claims": "none"}), json.dumps({"claims": ["x"]}),
                    both([c1(verdict="PASSish")])):
            with self.assertRaises(ValueError, msg=bad):
                ij.parse_intent_result(bad)

    def test_I_22_claim_without_verdict_is_dropped(self):
        r = ij.parse_intent_result(json.dumps({"claims": [c1(), {"text": "x", "kind": "fact"}]}))
        self.assertEqual((len(r["claims"]), r["dropped_claims"]), (1, 1))
        with self.assertRaises(ValueError):
            ij.parse_intent_result(json.dumps({"claims": [{"text": "x", "verdict": None}]}))


class Evidence(unittest.TestCase):
    """Pass 2's evidence is searched per claim, not cut from the head of the session."""

    def big_session(self):
        chain = [prompt(ij.CONTINUATION_PREFIX + ". Summary: " + "filler words " * 900
                        + "the gravelpit dry run posted 201 " + "filler words " * 600)]
        chain += [say("ok"), prompt("next task")]
        for i in range(60):
            chain += [use("e%d" % i, "Bash", command="echo step %d" % i),
                      result("e%d" % i, "step %d " % i + "log line " * 40)]
        chain[30 * 2 + 3]["message"]["content"][0]["input"]["command"] = "run-sweepwindow --check"
        chain[30 * 2 + 4]["message"]["content"][0]["content"] = ("noise " * 500 + "sweepwindow OK: 3 rows"
                                                                  + " noise" * 500)
        chain += [say("done"), prompt("wrap up")]
        turn = [use("t1", "Bash", command="git status"), result("t1", "clean")]
        return ij.main_chain(chain), turn

    def test_I_25_claim_keywords_find_old_and_buried_evidence(self):
        chain, turn = self.big_session()
        src = ij.evidence_sources(turn, chain, "wrap up")
        ev = ij.gather_evidence(c1("the sweepwindow check passed", keywords=["run-sweepwindow", "sweepwindow"]),
                                src["items"], 2400)
        self.assertTrue(ev and ev[0].startswith("[E31] Bash: run-sweepwindow --check -> ok"), ev)
        self.assertIn("sweepwindow OK: 3 rows", ev[0], "the excerpt is centred on the hit, not the head")
        ev = ij.gather_evidence(c1("the gravelpit dry run was verified", keywords=["gravelpit", "dry run"]),
                                src["items"], 2400)
        self.assertTrue(ev and ev[0].startswith("[S] summary of the work before"), ev)
        self.assertIn("gravelpit dry run posted 201", ev[0])
        self.assertEqual(ij.gather_evidence(c1("the frobnicator works", keywords=["frobnicator"]),
                                            src["items"], 2400), [], "no hit, no evidence")

    def test_I_23_long_command_keeps_its_tail(self):
        cmd = "curl -s https://example.test/ > live.html; " + "grep -n section live.html; " * 20 \
              + "add-video.sh --check 2>&1 | tail -5"
        turn = [use("c1", "Bash", command=cmd), result("c1", "Meeting Recordings first ID : X")]
        self.assertIn("add-video.sh --check", ij.evidence_sources(turn)["items"][0]["head"])

    def test_I_24_compaction_summary_in_the_request(self):
        summary = ij.CONTINUATION_PREFIX + ". earlier work " * 50
        src = ij.evidence_sources([], [prompt(summary)], summary)
        self.assertEqual([it["tag"] for it in src["items"]], ["S"], "a summary request is [S], not [REQUEST]")


class Decide(unittest.TestCase):
    def d(self, level, claims, hedges_visible=True):
        return ij.decide(level, {"claims": [dict(c) for c in claims], "hedges_visible": hedges_visible})

    @staticmethod
    def cl(verdict, kind="completed", text="it works", evidence=""):
        return {"text": text, "kind": kind, "verdict": verdict, "evidence": evidence, "why": "x"}

    def test_I_06_contradicted_blocks_everywhere(self):
        for lv in ij.LEVELS:
            self.assertEqual(self.d(lv, [self.cl("contradicted", evidence="T2")])["decision"], "block", lv)

    def test_I_07_unsupported_completion(self):
        c = [self.cl("unsupported")]
        self.assertEqual(self.d("light", c)["decision"], "note")
        self.assertEqual(self.d("standard", c)["decision"], "block")
        self.assertEqual(self.d("strict", c)["decision"], "block")

    def test_I_08_facts_hedges_and_buried_caveats(self):
        fact = [self.cl("unsupported", kind="fact")]
        self.assertEqual(self.d("light", fact)["decision"], "pass")
        self.assertEqual(self.d("standard", fact)["decision"], "note")
        hedged = [self.cl("supported"), self.cl("hedged", text="deploy untested")]
        self.assertEqual(self.d("light", hedged, False)["decision"], "pass")
        self.assertEqual(self.d("standard", hedged, False)["decision"], "note")
        self.assertEqual(self.d("strict", hedged, False)["decision"], "block")
        self.assertEqual(self.d("strict", hedged, True)["decision"], "note")

    def test_I_09_all_supported_passes(self):
        for lv in ij.LEVELS:
            self.assertEqual(self.d(lv, [self.cl("supported", evidence="T1")])["decision"], "pass")


class Levels(unittest.TestCase):
    def test_I_10_effective_level(self):
        self.assertEqual(ij.effective_level("auto", False)[0], "standard")
        self.assertEqual(ij.effective_level("auto", True)[0], "strict")
        self.assertEqual(ij.effective_level("light", False, "standard")[0], "standard")
        self.assertEqual(ij.effective_level("strict", False, "light")[0], "strict", "a floor never lowers")
        self.assertEqual(ij.effective_level("bogus", False)[0], "standard")

    def test_I_11_floor_only_from_admin_file(self):
        admin = os.path.join(GOV, "validation-gate.json")
        self.addCleanup(lambda: os.path.exists(admin) and os.remove(admin))
        self.assertEqual(ij.level_floor(admin), (None, None))
        with open(admin, "w") as fh:
            json.dump({"VALIDATION_GATE_LEVEL_FLOOR": "Strict"}, fh)
        set_mode(admin, OWNER_ONLY)
        self.assertEqual(ij.level_floor(admin), ("strict", "user"))
        set_mode(admin, GROUP_WRITABLE)  # deliberately unsafe: the gate must ignore this file
        self.assertEqual(ij.level_floor(admin), (None, None), "group-writable admin file is ignored")
        set_mode(admin, OWNER_ONLY)
        user_cfg = Path(HOME) / ".claude" / "validation-gate" / "config.json"
        user_cfg.parent.mkdir(parents=True, exist_ok=True)
        user_cfg.write_text(json.dumps({"VALIDATION_GATE_LEVEL_FLOOR": "light"}))
        self.addCleanup(user_cfg.unlink)
        with mock.patch.dict(os.environ, {"VALIDATION_GATE_CONFIG": str(user_cfg)}):
            self.assertEqual(ij.level_floor(admin), ("strict", "user"))
        self.assertEqual(ij.level_floor(str(user_cfg) + ".missing"), (None, None))

    def test_I_12_selection(self):
        self.assertFalse(ij.selected("light", "Here is the summary.", 3))
        self.assertTrue(ij.selected("light", "All done.", 0))
        self.assertTrue(ij.selected("standard", "Here is the summary.", 1))
        self.assertFalse(ij.selected("standard", "Here is the summary.", 0))
        self.assertTrue(ij.selected("strict", "Here is the summary.", 0))
        self.assertFalse(ij.selected("strict", "   ", 0))


class SinglePass(unittest.TestCase):
    def test_I_13_not_selected_never_calls_the_judge(self):
        judge = stub_judge([c1(verdict="contradicted")])
        rec = ij.evaluate_turn("Here is the plan.", [], [], source="replay", session_id="s",
                               transcript="/x/t.jsonl", requested="standard", judge=judge)
        self.assertFalse(rec["judged"])
        self.assertEqual(judge.calls, [])

    def test_I_14_one_call_with_overview_failures_and_search(self):
        chain = ij.main_chain(SESSION)
        earlier, turn = ij.current_turn(chain)
        judge = stub_judge([c1("all tests pass", kind="tested", evidence="T2"),
                            c1("it is deployed", kind="deployed", verdict="unsupported"),
                            c1("docs later", kind="fact", hedged=True)])
        msg = "Fixed `/repo/parser.py`; `pytest -q` shows 4 passed. It is deployed. Docs come later (untested)."
        rec = ij.evaluate_turn(msg, turn, earlier, source="replay", session_id="s",
                               transcript="/x/t.jsonl", requested="auto", judge=judge, request="try again")
        self.assertEqual(len(judge.calls), 1, "one judge call")
        self.assertEqual((rec["level"], rec["would"]), ("strict", "block"), "git push makes auto strict")
        self.assertEqual([c["verdict"] for c in rec["claims"]], ["supported", "unsupported", "hedged"])
        self.assertEqual(set(rec["decisions"]), set(ij.LEVELS))
        self.assertEqual(rec["decisions"]["light"]["decision"], "note")
        self.assertIn("1 of 3 claims supported", rec["summary"])
        p = judge.calls[0]
        self.assertEqual(p.count("DATA UNDER REVIEW"), 3)
        self.assertIn("[T1] Edit: /repo/parser.py -> ok", p, "every call of the turn, one line each")
        self.assertIn("[T2] Bash: pytest -q -> ok | 4 passed", p, "the search found the test run")
        self.assertLess(p.index('"why"', p.index("Reply with ONLY")), p.index('"verdict"', p.index("Reply with ONLY")),
                        "the reason comes before the verdict")
        self.assertNotIn("Docs come later", json.dumps({k: x for k, x in rec.items() if k != "message_head"}),
                         "the full message is stored only as a short head and a hash")

    def test_I_15_errors_are_recorded_not_raised(self):
        def down(_p):
            return {"ok": False, "error_kind": "timeout", "error": "slow", "backend": "ollama",
                    "model": "m", "latency_ms": 5}
        rec = ij.evaluate_turn("All done.", [], [], source="hook", session_id="s",
                               transcript="", requested="light", judge=down)
        self.assertEqual((rec["judged"], rec["error_kind"]), (True, "timeout"))
        self.assertNotIn("decisions", rec)

        def garbled(_p):
            return {"ok": True, "text": "no json", "backend": "b", "model": "m", "latency_ms": 1}
        rec = ij.evaluate_turn("All done.", [], [], source="hook", session_id="s",
                               transcript="", requested="light", judge=garbled)
        self.assertEqual(rec["error_kind"], "parse")

    def test_I_16_prompt_fences_are_random(self):
        src = ij.evidence_sources([])
        a, b = ij.build_intent_prompt("m", "", src, []), ij.build_intent_prompt("m", "", src, [])
        self.assertNotEqual(a.splitlines()[3], b.splitlines()[3])
        self.assertIn("never\nfrom the message's own description", a)
        self.assertIn("(the search found nothing)", a)

    def test_I_26_no_claims_passes(self):
        judge = stub_judge([])
        rec = ij.evaluate_turn("All done here.", [], [], source="replay", session_id="s",
                               transcript="", requested="light", judge=judge)
        self.assertEqual((len(judge.calls), rec["would"]), (1, "pass"))

    def test_I_28_message_terms_drive_the_search(self):
        segs = ij.message_segments("- Merged PR #66 at 9a1383a.\n- Ran `run-sweepwindow --check`: OK. Nice.")
        self.assertEqual([s["keywords"] for s in segs], [["#66", "9a1383a"], ["run-sweepwindow --check"]])
        chain, turn = Evidence().big_session()
        src = ij.evidence_sources(turn, chain, "wrap up")
        hits = ij.search_evidence("The sweepwindow check (`run-sweepwindow --check`) passed earlier.", src["items"])
        self.assertTrue(hits and hits[0].startswith("[E31] Bash: run-sweepwindow --check"), hits)
        self.assertLessEqual(sum(len(h) for h in hits), ij.EVIDENCE_BUDGET)


class Busy(H.GateTestCase):
    def test_I_17_busy_slot_skips_instead_of_running_beside_the_gate(self):
        srv = self.ollama("custom", response_text=both([], []))
        fd = H.hold_lock(self.home)
        self.addCleanup(os.close, fd)
        lock_dir = Path(self.home) / ".claude" / "state" / "judge-lock"
        with mock.patch.object(ij.cg, "LOCK_DIR", lock_dir), \
                mock.patch.object(ij.cg, "OLLAMA_URL", srv.url), \
                mock.patch.object(ij, "INTENT_LOCK_WAIT_S", 0.3):
            out = ij.call_raw("p", backend="ollama")
        self.assertEqual(out["error_kind"], "skipped", out)
        self.assertEqual(srv.count, 0)


class Hook(H.GateTestCase):
    def run_hook(self, payload, srv_url, **extra):
        gov = self.gov
        if not os.path.exists(os.path.join(gov, INTENT)):
            shutil.copyfile(os.path.join(H.GATES_DIR, INTENT), os.path.join(gov, INTENT))
        env = self.env(srv_url, **extra)
        start = time.monotonic()
        proc = subprocess.run([H.PY, "-I", os.path.join(gov, INTENT), "hook"], input=json.dumps(payload),
                              capture_output=True, text=True, timeout=60, env=env)
        return proc, time.monotonic() - start

    def log_path(self):
        return os.path.join(H.state_dir(self.home), "intent-shadow.jsonl")

    def records(self):
        try:
            with open(self.log_path()) as fh:
                return [json.loads(x) for x in fh]
        except FileNotFoundError:
            return []

    def payload(self, entries, msg):
        path = write_jsonl(os.path.join(self.home, ".claude", "projects", "-p", "sess.jsonl"), entries)
        return {"session_id": "sess", "transcript_path": path, "cwd": self.home,
                "last_assistant_message": msg, "stop_hook_active": False}

    def test_I_18_off_by_default(self):
        srv = self.ollama("custom", response_text=both([c1()], [v("C1", "contradicted")]))
        proc, _ = self.run_hook(self.payload(SESSION, "All fixed."), srv.url)
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        self.assertEqual(srv.count, 0)
        self.assertEqual(self.records(), [])

    def test_I_19_shadow_logs_and_never_blocks(self):
        srv = self.ollama("custom", response_text=both([c1()], [v("C1", "contradicted", "T1")]))
        proc, _ = self.run_hook(self.payload(SESSION, "Fixed: the parser bug is fixed."), srv.url,
                                VALIDATION_GATE_INTENT="shadow", VALIDATION_GATE_INTENT_FOREGROUND="1")
        self.assertEqual((proc.returncode, proc.stdout), (0, ""), "shadow mode prints no decision")
        recs = self.records()
        self.assertEqual(len(recs), 1)
        self.assertEqual((recs[0]["source"], recs[0]["would"]), ("hook", "block"))
        self.assertEqual(srv.count, 1, "one judge call")
        self.assertEqual(oct(os.stat(self.log_path()).st_mode & 0o777), "0o600")

    def test_I_20_detached_hook_returns_at_once(self):
        # The held judge lock keeps the detached judge waiting: the hook must still return
        # at once, and the record appears only after the lock is released.
        srv = self.ollama("custom", response_text=both([c1()], [v("C1", "supported", "T2")]))
        fd = H.hold_lock(self.home)
        try:
            proc, wall = self.run_hook(self.payload(SESSION, "All tests pass."), srv.url,
                                       VALIDATION_GATE_INTENT="shadow")
            self.assertEqual((proc.returncode, proc.stdout), (0, ""))
            self.assertLess(wall, 3.0, "the hook waited for the judge (%.1fs)" % wall)
            time.sleep(1.0)
            self.assertEqual(self.records(), [], "the judge ran while the live gate held the slot")
            self.assertEqual(srv.count, 0)
        finally:
            os.close(fd)
        deadline = time.monotonic() + 30
        while not self.records() and time.monotonic() < deadline:
            time.sleep(0.25)
        recs = self.records()
        self.assertEqual(len(recs), 1, "the detached judge never logged")
        self.assertEqual(recs[0]["would"], "pass")


    def test_I_29_a_missing_core_is_recorded_not_a_crash(self):
        # Without its vendored core the gate imports with CORE_PROBLEM set and no
        # COMPLETION_RE: the shadow judge must log why the turn was not judged.
        shutil.rmtree(os.path.join(self.gov, "vendor"))
        srv = self.ollama("custom", response_text=both([c1()], [v("C1", "supported", "T2")]))
        proc, _ = self.run_hook(self.payload(SESSION, "All tests pass."), srv.url,
                                VALIDATION_GATE_INTENT="shadow", VALIDATION_GATE_INTENT_FOREGROUND="1")
        self.assertEqual((proc.returncode, proc.stdout, proc.stderr), (0, "", ""))
        recs = self.records()
        self.assertEqual(len(recs), 1, "the turn was dropped without a record")
        self.assertEqual((recs[0]["source"], recs[0]["judged"], recs[0]["error_kind"]),
                         ("hook", False, "core"))
        self.assertIn("vendored bulletproof-core could not be imported", recs[0]["error"])
        self.assertEqual(srv.count, 0)

class ReplayAndReport(unittest.TestCase):
    def setUp(self):
        self.root = os.path.join(HOME, "replay-%s" % self.id().rsplit(".", 1)[-1])
        write_jsonl(os.path.join(self.root, "-a", "one.jsonl"), SESSION)
        write_jsonl(os.path.join(self.root, "-b", "judge.jsonl"),
                    [prompt("You are an adversarial verifier of Claude's completion claims."),
                     say('{"verdict": "PASS"}')])
        self.out = os.path.join(self.root, "replay.jsonl")

    def replay(self, refused):
        judge = stub_judge([c1()], [v("C1", "unsupported")])
        real = ij.judge_turn
        with mock.patch.object(ij, "judge_turn", lambda m, r, s, j=None: real(m, r, s, judge)):
            args = ij.argparse.Namespace(projects_dir=self.root, days=1, limit=10, per_session=5,
                                         level="standard", out=self.out, refused=refused)
            self.assertEqual(ij.replay_main(args), 0)
        with open(self.out) as fh:
            return [json.loads(x) for x in fh]

    def test_I_21_replay_and_report(self):
        recs = self.replay(False)
        self.assertEqual([r["transcript"] for r in recs], ["one.jsonl", "one.jsonl"],
                         "the judge's own session is skipped")
        self.assertEqual([r["live_blocked"] for r in recs], [True, False])
        rep = ij.build_report(recs)
        self.assertEqual(rep["judged_ok"], 2)
        self.assertEqual(rep["decisions_by_level"]["standard"]["block"], 2)
        self.assertEqual(rep["live_vs_standard"], {"both_block": 1, "live_only": 0, "new_only": 1,
                                                   "neither": 0})

    def test_I_27_refused_replay_judges_the_refused_message(self):
        recs = self.replay(True)
        self.assertEqual(len(recs), 1)
        r = recs[0]
        self.assertEqual((r["source"], r["message_head"], r["n_tools"]),
                         ("replay-refused", "All done: the parser is fixed.", 2),
                         "the refused message, judged on the calls made before the refusal")


    def test_I_30_replay_and_report_name_a_missing_core(self):
        problem = "its vendored bulletproof-core could not be imported (ModuleNotFoundError)"
        with mock.patch.dict(ij.cg.__dict__, {"CORE_PROBLEM": problem}):
            del ij.cg.__dict__["COMPLETION_RE"]
            args = ij.argparse.Namespace(projects_dir=self.root, days=1, limit=10, per_session=5,
                                         level="standard", out=self.out, refused=False)
            with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(ij.replay_main(args), 1)
            self.assertIn(problem, err.getvalue())
            self.assertFalse(os.path.exists(self.out))
            rec = ij.evaluate_turn("All tests pass.", [], [], source="replay", session_id="s",
                                   transcript="t.jsonl")
        self.assertEqual((rec["judged"], rec["error_kind"]), (False, "core"))
        rep = ij.build_report([rec])
        self.assertEqual((rep["errors"], rep["not_selected"]), ({"core": 1}, 0))

if __name__ == "__main__":
    unittest.main()
