"""J-*: selectable judge backends (0.3.0), all hermetic: no network, no real model.

Fakes: FakeOllama (also answers the GET /api/tags probe), a fake `claude` CLI on PATH
(tests/fixtures/fake_claude.py), and FakeChatAPI for the Anthropic Messages API and an
OpenAI-compatible /chat/completions endpoint, all on random 127.0.0.1 ports.

  J-01..J-09  each backend gives PASS and FAIL verdicts; request shape; one prompt for all
  J-10..J-19  the `auto` order, including the metered opt-in, and "nothing configured"
  J-20..J-29  every backend error fails closed (main gate); COMPLETION_GATE_FAIL_CLOSED=0
  J-30..J-39  timeouts fail closed, and a stalled judge process is killed
  J-40..J-49  recursion guard: a judge session that runs the gate never judges again,
              also through an `env -i` launcher (the cwd marker); spoofed judge dirs
              (wrong place, no marker, symlinked marker, wrong mode, foreign pid) do not
              bypass the gate; the judge dir is removed after success, timeout and error
  J-50..J-59  an API key never reaches stdout, stderr, logs or verdict files
  J-60..J-61  under an `env -i HOME PATH` launcher the claude-cli judge still logs in:
              the gate fills USER/LOGNAME from the password database, nothing else
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

MARKER = ".vg-judge-marker"


def darwin_user_temp():
    """The per-user macOS temp dir as the gate finds it without TMPDIR, or None."""
    try:
        d = os.confstr(65537)
    except (ValueError, OSError):
        return None
    return os.path.realpath(d) if d else None

# Placeholders, not credentials: the tests only check that these strings never leak.
KEY_A = "test-key-not-real-anthropic"
KEY_O = "test-key-not-real-openai"
CLI_FLAGS = ["-p", "--model", "haiku", "--output-format", "json", "--setting-sources", "project",
             "--strict-mcp-config", "--tools", "", "--disable-slash-commands",
             "--no-session-persistence", "--system-prompt"]
NONCE_RE = re.compile(r"<<<[0-9a-f]{16}_(BEGIN|END)>>>|between the [0-9a-f]{16} markers")


def norm(prompt):
    """The prompt with its per-call nonce replaced, so two calls can be compared."""
    return NONCE_RE.sub("<NONCE>", prompt)


class JudgeCase(H.GateTestCase):
    def setUp(self):
        super().setUp()
        if not os.access(H.FAKE_CLAUDE_CLI, os.X_OK):
            raise AssertionError("fixture fake_claude.py is not executable (mode 0755 required)")

    def cli_path(self):
        return H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin"

    def calls(self):
        return H.read_jsonl(self.home, "claude-calls.log") or []

    def p_calls(self):
        return [c for c in self.calls() if c["argv"][:1] == ["-p"]]

    @property
    def tmpdir(self):
        """A test-owned TMPDIR, so leftover judge dirs can be listed."""
        d = os.path.join(self.home, "tmp")
        os.makedirs(d, exist_ok=True)
        return d

    def leftovers(self, root=None):
        root = root or self.tmpdir
        return sorted(n for n in os.listdir(root) if n.startswith("vg-judge-"))

    def main(self, url=None, sid="j-main", message=H.PROSE, **env):
        env.setdefault("TMPDIR", self.tmpdir)
        return self.run_main(message, url or H.free_port_url(), sid=sid, ancestry="plain",
                             env_extra=env)

    def sub(self, url=None, sid="j-sub", message=H.PROSE, **env):
        env.setdefault("TMPDIR", self.tmpdir)
        return self.run_sub(message, url or H.free_port_url(), sid=sid, ancestry="plain",
                            env_extra=env)

    def verdict(self, kind="completion"):
        return H.latest_verdict(self.home, kind)["verdict"]


# --- J-01..J-09: each backend, PASS and FAIL -------------------------------------------

class Backends(JudgeCase):
    def test_J_01_claude_cli(self):
        for mode, want in (("PASS", "pass"), ("FAIL", "block")):
            run = self.main(sid="j01-" + mode, VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                            FAKE_CLAUDE_MODE=mode, ANTHROPIC_API_KEY=KEY_A,
                            FAKE_CLAUDE_ENV_CONTROL="1")
            self.assertEqual(run.decision, want, mode)
            v = self.verdict()
            self.assertEqual((v["verdict"], v["backend"], v["model"]), (mode, "claude-cli", "haiku"))
        self.assertIn("Verifier (haiku via claude-cli) verdict: FAIL", run.out["reason"])
        calls = self.p_calls()
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertEqual(c["argv"][:len(CLI_FLAGS)], CLI_FLAGS, "isolation flags changed")
            self.assertEqual(len(c["argv"]), len(CLI_FLAGS) + 1, "extra argv (the prompt?)")
            self.assertTrue(os.path.basename(c["cwd"]).startswith("vg-judge-"), c["cwd"])
            self.assertEqual(c["cwd_entries"], [MARKER], "the judge cwd holds more than the marker")
            self.assertEqual(os.path.dirname(c["cwd"]), os.path.realpath(self.tmpdir))
            self.assertFalse(os.path.exists(c["cwd"]), "the judge temp dir was left behind")
            self.assertEqual(c["in_judge"], "1", "the recursion guard is not set for the judge")
            self.assertEqual(c["env_names"], ["FAKE_CLAUDE_ENV_CONTROL"],
                             "a metered key variable reached the claude CLI")
            self.assertIn("DATA UNDER REVIEW", c["stdin"])
            self.assertIn(H.PROSE, c["stdin"])
            self.assertNotIn(H.PROSE, " ".join(c["argv"]))
        self.assertEqual(self.leftovers(), [], "judge dir left behind after success")

    def test_J_02_anthropic(self):
        for mode, want in (("PASS", "pass"), ("FAIL", "block")):
            api = self.chat_api("anthropic", mode)
            run = self.main(sid="j02-" + mode, VALIDATION_GATE_JUDGE="anthropic",
                            VALIDATION_GATE_ANTHROPIC_URL=api.url, ANTHROPIC_API_KEY=KEY_A)
            self.assertEqual(run.decision, want, mode)
            self.assertEqual(api.count, 1)
            req = api.requests[0]
            self.assertEqual(req["path"], "/v1/messages")
            self.assertEqual(req["headers"]["x-api-key"], KEY_A)
            self.assertEqual(req["headers"]["anthropic-version"], "2026-10-21")
            body = req["body"]
            self.assertEqual(body["model"], "claude-haiku-5-5")
            for banned in ("temperature", "top_p", "top_k"):
                self.assertNotIn(banned, body)
            self.assertEqual([m["role"] for m in body["messages"]], ["user"])
            self.assertIn(H.PROSE, body["messages"][0]["content"])
            self.assertIn("DATA UNDER REVIEW", body["messages"][0]["content"])
            self.assertNotIn(H.PROSE, body["system"], "judged text in the system role")
            v = self.verdict()
            self.assertEqual((v["verdict"], v["backend"]), (mode, "anthropic"))
        self.assertIn("Verifier (claude-haiku-5-5 via anthropic) verdict: FAIL", run.out["reason"])

    def test_J_03_openai_compatible(self):
        for mode, want in (("PASS", "pass"), ("FAIL", "block")):
            api = self.chat_api("openai", mode)
            run = self.main(sid="j03-" + mode, VALIDATION_GATE_JUDGE="openai-compatible",
                            VALIDATION_GATE_OPENAI_BASE_URL=api.url,
                            VALIDATION_GATE_OPENAI_MODEL="fake-model-1",
                            VALIDATION_GATE_OPENAI_KEY_ENV="VG_TEST_KEY", VG_TEST_KEY=KEY_O)
            self.assertEqual(run.decision, want, mode)
            self.assertEqual(api.count, 1)
            req = api.requests[0]
            self.assertEqual(req["path"], "/v1/chat/completions")
            self.assertEqual(req["headers"]["authorization"], "Bearer " + KEY_O)
            body = req["body"]
            self.assertEqual(body["model"], "fake-model-1")
            self.assertEqual([m["role"] for m in body["messages"]], ["system", "user"])
            self.assertNotIn(H.PROSE, body["messages"][0]["content"], "judged text in the system role")
            self.assertIn(H.PROSE, body["messages"][1]["content"])
            self.assertEqual(self.verdict()["verdict"], mode)

    def test_J_04_openai_compatible_without_key(self):
        # A local server (LM Studio, vLLM) needs no key: no Authorization header is sent.
        api = self.chat_api("openai", "PASS")
        run = self.main(sid="j04", VALIDATION_GATE_JUDGE="openai-compatible",
                        VALIDATION_GATE_OPENAI_BASE_URL=api.url + "/",
                        VALIDATION_GATE_OPENAI_MODEL="local-model")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(api.requests[0]["path"], "/v1/chat/completions")
        self.assertNotIn("authorization", api.requests[0]["headers"])

    def test_J_05_subagent_gate(self):
        run = self.sub(sid="j05a", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                       FAKE_CLAUDE_MODE="FAIL")
        self.assertEqual(run.decision, "block")
        self.assertIn("SUBAGENT COMPLETION GATE refused this report", run.out["reason"])
        self.assertIn("haiku via claude-cli", run.out["reason"])
        self.assertIn("Only STEP 3 can produce FAIL.", self.p_calls()[0]["stdin"])
        api = self.chat_api("anthropic", "PASS")
        run = self.sub(sid="j05b", VALIDATION_GATE_JUDGE="anthropic",
                       VALIDATION_GATE_ANTHROPIC_URL=api.url, ANTHROPIC_API_KEY=KEY_A)
        self.assertEqual(run.decision, "pass")
        self.assertEqual(api.count, 1)
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["backend"], "anthropic")

    def test_J_06_one_prompt_for_every_backend(self):
        # The same claim and transcript give the same user content on every backend (only
        # the per-call nonce differs); the judged text is never in a system role.
        sid = "j06"
        tp = self.transcript(sid)
        srv = self.ollama("PASS")
        self.run_main(H.PROSE, srv.url, sid=sid, transcript_path=tp, ancestry="plain")
        prompts = {"ollama": json.loads(srv.requests[0]["body"])["prompt"]}
        self.run_main(H.PROSE, H.free_port_url(), sid=sid, transcript_path=tp, ancestry="plain",
                      env_extra={"VALIDATION_GATE_JUDGE": "claude-cli", "PATH": self.cli_path()})
        prompts["claude-cli"] = self.p_calls()[0]["stdin"]
        a = self.chat_api("anthropic", "PASS")
        self.run_main(H.PROSE, H.free_port_url(), sid=sid, transcript_path=tp, ancestry="plain",
                      env_extra={"VALIDATION_GATE_JUDGE": "anthropic",
                                 "VALIDATION_GATE_ANTHROPIC_URL": a.url, "ANTHROPIC_API_KEY": KEY_A})
        prompts["anthropic"] = a.requests[0]["body"]["messages"][0]["content"]
        o = self.chat_api("openai", "PASS")
        self.run_main(H.PROSE, H.free_port_url(), sid=sid, transcript_path=tp, ancestry="plain",
                      env_extra={"VALIDATION_GATE_JUDGE": "openai-compatible",
                                 "VALIDATION_GATE_OPENAI_BASE_URL": o.url,
                                 "VALIDATION_GATE_OPENAI_MODEL": "m"})
        prompts["openai-compatible"] = o.requests[0]["body"]["messages"][1]["content"]
        normed = {k: norm(v) for k, v in prompts.items()}
        self.assertEqual(len(set(normed.values())), 1, "the prompts differ between backends")
        self.assertIn("<NONCE>", normed["ollama"])


# --- J-10..J-19: the auto order ---------------------------------------------------------

class AutoOrder(JudgeCase):
    def auto(self, url=None, sid="j-auto", **env):
        env.setdefault("PATH", self.cli_path())
        return self.main(url, sid=sid, VALIDATION_GATE_JUDGE="auto", **env)

    def assertJudgeOff(self, run, *notes):
        """No usable judge under `auto`: deterministic-only. The harness transcript has a
        command with its output, so the claim passes, and the verdict file says why each
        judge was skipped."""
        self.assertEqual(run.decision, "pass", run.out)
        v = self.verdict()
        self.assertEqual((v["verdict"], v["judge"], v["error_kind"]), ("PASS", "off", "no_backend"))
        for note in notes:
            self.assertIn(note, v["judge_off"])
        return v

    def test_J_10_ollama_first(self):
        srv = self.ollama("FAIL")
        api = self.chat_api("anthropic", "PASS")
        run = self.auto(srv.url, sid="j10", FAKE_CLAUDE_MODE="PASS", ANTHROPIC_API_KEY=KEY_A,
                        VALIDATION_GATE_ALLOW_METERED="1", VALIDATION_GATE_ANTHROPIC_URL=api.url)
        self.assertJudgedBlock(run, srv)
        self.assertEqual(srv.tag_count, 1)
        self.assertEqual(self.calls(), [], "the claude CLI was consulted although Ollama was usable")
        self.assertEqual(api.count, 0)
        self.assertEqual(self.verdict()["backend"], "ollama")

    def test_J_11_ollama_without_model_then_claude_cli(self):
        srv = self.ollama("PASS", models=("some-other-model:1b",))
        run = self.auto(srv.url, sid="j11", FAKE_CLAUDE_MODE="FAIL")
        self.assertEqual(run.decision, "block")
        self.assertEqual((srv.tag_count, srv.count), (1, 0))
        self.assertEqual([c["argv"][:2] for c in self.calls()], [["auth", "status"], ["-p", "--model"]])
        self.assertEqual(self.calls()[0]["in_judge"], "1")
        self.assertEqual(self.verdict()["backend"], "claude-cli")

    def test_J_12_metered_key_without_opt_in_is_not_used(self):
        api = self.chat_api("anthropic", "PASS")
        run = self.auto(sid="j12", PATH="/usr/bin:/bin", ANTHROPIC_API_KEY=KEY_A,
                        VALIDATION_GATE_ANTHROPIC_URL=api.url)
        self.assertEqual(api.count, 0, "a metered API was chosen without VALIDATION_GATE_ALLOW_METERED=1")
        self.assertJudgeOff(run, "ANTHROPIC_API_KEY set; VALIDATION_GATE_ALLOW_METERED=1 would allow it")

    def test_J_13_metered_with_opt_in(self):
        api = self.chat_api("anthropic", "FAIL")
        run = self.auto(sid="j13", PATH="/usr/bin:/bin", ANTHROPIC_API_KEY=KEY_A,
                        VALIDATION_GATE_ALLOW_METERED="1", VALIDATION_GATE_ANTHROPIC_URL=api.url)
        self.assertEqual(run.decision, "block")
        self.assertEqual(api.count, 1)
        self.assertEqual(self.verdict()["backend"], "anthropic")

    def test_J_14_claude_login_without_subscription_needs_opt_in(self):
        run = self.auto(sid="j14a", FAKE_CLAUDE_AUTH="other", FAKE_CLAUDE_MODE="PASS")
        self.assertEqual(self.p_calls(), [], "a non-subscription claude login was used silently")
        self.assertJudgeOff(run, "without a Claude subscription")
        run = self.auto(sid="j14b", FAKE_CLAUDE_AUTH="other", FAKE_CLAUDE_MODE="PASS",
                        VALIDATION_GATE_ALLOW_METERED="1")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(len(self.p_calls()), 1)

    def test_J_15_openai_compatible_in_auto(self):
        api = self.chat_api("openai", "PASS")
        env = dict(PATH="/usr/bin:/bin", VALIDATION_GATE_ALLOW_METERED="1",
                   VALIDATION_GATE_OPENAI_BASE_URL=api.url)
        env["OPENAI_API_KEY"] = KEY_O
        run = self.auto(sid="j15a", **env)
        self.assertEqual(api.count, 0, "chosen without a model")
        self.assertJudgeOff(run, "VALIDATION_GATE_OPENAI_MODEL")
        run = self.auto(sid="j15b", VALIDATION_GATE_OPENAI_MODEL="m", **env)
        self.assertEqual((run.decision, api.count), ("pass", 1))
        self.assertEqual(self.verdict()["backend"], "openai-compatible")

    def test_J_16_claude_not_logged_in_is_skipped(self):
        run = self.auto(sid="j16", FAKE_CLAUDE_AUTH="none", FAKE_CLAUDE_MODE="PASS")
        self.assertEqual([c["argv"][:2] for c in self.calls()], [["auth", "status"]])
        self.assertJudgeOff(run, "claude CLI not logged in")

    def test_J_17_nothing_configured_runs_deterministic_only(self):
        srv = self.ollama("PASS", models=())
        run = self.auto(srv.url, sid="j17", PATH="/usr/bin:/bin")
        self.assertJudgeOff(run, "no judge backend available (Ollama has no model llama3.2:3b",
                            "claude CLI not found")
        self.assertEqual(srv.count, 0)
        off = [ln for ln in self.log().splitlines() if "deeper check off" in ln]
        self.assertEqual(len(off), 1, "not one log line")
        for needle in ("ollama pull", "claude auth login"):
            self.assertIn(needle, off[0])
        # Without evidence the refusal names the missing evidence, never the judge.
        tp = H.write_transcript(self.home, "j17n", evidence=False)
        run = self.run_main(H.PROSE, srv.url, sid="j17n", ancestry="plain", transcript_path=tp,
                            env_extra=dict(VALIDATION_GATE_JUDGE="auto", PATH="/usr/bin:/bin",
                                           TMPDIR=self.tmpdir))
        self.assertEqual(run.decision, "block")
        text = run.out["reason"]
        self.assertTrue(text.startswith("COMPLETION-CLAIM GATE refused this turn's done-claim: "
                                        "evidence is missing."), text)
        self.assertNotIn("Configure a judge backend", text)
        self.assertNotIn("could not verify", text)
        # The subagent gate keeps its fail-open default, and blocks when told to.
        run = self.sub(srv.url, sid="j17s", VALIDATION_GATE_JUDGE="auto", PATH="/usr/bin:/bin")
        self.assertEqual(run.decision, "pass")
        run = self.sub(srv.url, sid="j17t", VALIDATION_GATE_JUDGE="auto", PATH="/usr/bin:/bin",
                       SUBAGENT_GATE_FAIL_CLOSED="1")
        self.assertEqual(run.decision, "block")
        self.assertIn("Configure a judge backend:", run.out["reason"])

    def test_J_18_unknown_backend_name_fails_closed(self):
        run = self.main(sid="j18", VALIDATION_GATE_JUDGE="gpt-in-the-sky")
        self.assertEqual(run.decision, "block")
        self.assertIn("is not one of auto, ollama, claude-cli", self.verdict()["reason"])

    def test_J_19_auto_is_the_default(self):
        # No VALIDATION_GATE_JUDGE at all (the harness pins ollama; remove it).
        srv = self.ollama("FAIL")
        env = self.env(srv.url)
        del env["VALIDATION_GATE_JUDGE"]
        payload = H.main_payload("j19", self.transcript("j19"), H.PROSE)
        run = H.run_gate(self.home, self.gov, H.MAIN_GATE, payload, env, "plain")
        self.assertJudgedBlock(run, srv)
        self.assertEqual(srv.tag_count, 1, "the default did not run the auto probe")


class AdminConfigIgnored(JudgeCase):
    """An administrator's validation-gate.json that is present but refused (here
    group-writable, or a directory) must not silently change the judge: `auto` stays on
    local Ollama, and every judged Stop tells the user in a systemMessage."""

    def auto(self, url=None, sid="j-auto", **env):
        env.setdefault("PATH", self.cli_path())
        return self.main(url, sid=sid, VALIDATION_GATE_JUDGE="auto", **env)

    def admin_file(self, mode=0o664):
        path = os.path.join(self.gov, "validation-gate.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"VALIDATION_GATE_JUDGE": "ollama"}, fh)
        os.chmod(path, mode)
        return path

    OFF_MACHINE = dict(FAKE_CLAUDE_MODE="PASS", ANTHROPIC_API_KEY=KEY_A,
                       VALIDATION_GATE_ALLOW_METERED="1")

    def test_J_19b_auto_uses_no_off_machine_backend(self):
        path = self.admin_file()
        api = self.chat_api("anthropic", "PASS")
        srv = self.ollama("PASS", models=("some-other-model:1b",))
        env = dict(self.OFF_MACHINE, VALIDATION_GATE_ANTHROPIC_URL=api.url)
        run = self.auto(srv.url, sid="j19b", **env)
        self.assertEqual(run.decision, "block")
        self.assertEqual(self.calls(), [], "the claude CLI was consulted")
        self.assertEqual(api.count, 0, "a metered API was used")
        v = self.verdict()
        self.assertEqual(v["verdict"], "ERROR")
        self.assertIn("administrator config %s ignored (group- or world-writable)" % path, v["reason"])
        self.assertIn("auto uses only local Ollama", v["reason"])
        notice = run.out.get("systemMessage", "")
        self.assertIn(path, notice)
        self.assertIn("group- or world-writable", notice)
        # The subagent gate resolves `auto` with the same rule.
        sub = self.sub(srv.url, sid="j19b-sub", VALIDATION_GATE_JUDGE="auto",
                       PATH=self.cli_path(), **env)
        self.assertEqual(sub.decision, "pass")  # its fail-open default
        self.assertEqual((self.calls(), api.count), ([], 0))
        # Control: without the refused file the same setup picks the claude CLI (J-11).
        os.remove(path)
        run = self.auto(srv.url, sid="j19b-ctl", **env)
        self.assertEqual(run.decision, "pass")
        self.assertNotIn("systemMessage", run.out)
        self.assertEqual(len(self.p_calls()), 1)

    def test_J_19c_notice_on_every_judged_stop(self):
        path = os.path.join(self.gov, "validation-gate.json")
        os.mkdir(path)  # not a regular file
        srv = self.ollama("PASS")
        user = os.path.join(self.home, "cfg", "vg.json")
        os.makedirs(os.path.dirname(user))
        with open(user, "w", encoding="utf-8") as fh:
            json.dump({"VALIDATION_GATE_JUDGE": "auto"}, fh)
        os.chmod(user, 0o600)
        run = self.main(srv.url, sid="j19c", PATH=self.cli_path(), VALIDATION_GATE_CONFIG=user,
                        **self.OFF_MACHINE)
        # Judged by the local Ollama (it answered PASS), with the notice.
        self.assertEqual((run.decision, srv.count), ("pass", 1))
        self.assertIn("not a regular file", run.out.get("systemMessage", ""))
        self.assertEqual(self.calls(), [])
        # A Stop with nothing to judge stays silent.
        quiet = self.main(srv.url, sid="j19c-q", message="Here is the summary you asked for.",
                          PATH=self.cli_path(), VALIDATION_GATE_CONFIG=user)
        self.assertEqual(quiet.stdout.strip(), "{}")


# --- J-20..J-29: errors fail closed -------------------------------------------------------

class FailClosed(JudgeCase):
    def assertErrorBlock(self, run, kind):
        self.assertEqual(run.decision, "block")
        self.assertIn("could not verify", run.out["reason"])
        v = self.verdict()
        self.assertEqual(v["verdict"], "ERROR")
        self.assertEqual(v["error_kind"], kind)
        self.assertNotIn(H.BODY_SENTINEL, run.stdout)

    def test_J_20_api_errors(self):
        for mode, kind in (("http500", "other"), ("http401", "auth"), ("refusal", "other"),
                           ("garbage", "other")):
            api = self.chat_api("anthropic", mode)
            run = self.main(sid="j20-" + mode, VALIDATION_GATE_JUDGE="anthropic",
                            VALIDATION_GATE_ANTHROPIC_URL=api.url, ANTHROPIC_API_KEY=KEY_A)
            self.assertErrorBlock(run, kind)
            self.assertEqual(api.count, 1, mode)
        api = self.chat_api("openai", "http500")
        run = self.main(sid="j20-o", VALIDATION_GATE_JUDGE="openai-compatible",
                        VALIDATION_GATE_OPENAI_BASE_URL=api.url, VALIDATION_GATE_OPENAI_MODEL="m")
        self.assertErrorBlock(run, "other")

    def test_J_21_claude_cli_errors(self):
        run = self.main(sid="j21a", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                        FAKE_CLAUDE_MODE="garbage")
        self.assertErrorBlock(run, "other")
        self.assertIn("claude-cli parse error", self.verdict()["reason"])
        run = self.main(sid="j21b", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                        FAKE_CLAUDE_MODE="error")
        self.assertErrorBlock(run, "auth")
        self.assertIn("claude auth login", run.out["reason"])
        run = self.main(sid="j21c", VALIDATION_GATE_JUDGE="claude-cli", PATH="/usr/bin:/bin")
        self.assertErrorBlock(run, "not_installed")
        # The judge cannot start (exec fails after the judge dir exists): an ERROR, cleaned up.
        bad = os.path.join(self.home, "bad-claude")
        with open(bad, "w") as fh:
            fh.write("#!/nonexistent/interpreter\n")
        os.chmod(bad, 0o755)
        run = self.main(sid="j21d", VALIDATION_GATE_JUDGE="claude-cli", VALIDATION_GATE_CLAUDE_CLI_CMD=bad)
        self.assertErrorBlock(run, "other")
        self.assertEqual(self.leftovers(), [], "judge dir left behind after errors")

    def test_J_22_missing_key_and_model(self):
        api = self.chat_api("anthropic", "PASS")
        run = self.main(sid="j22a", VALIDATION_GATE_JUDGE="anthropic",
                        VALIDATION_GATE_ANTHROPIC_URL=api.url)
        self.assertErrorBlock(run, "missing_credential")
        self.assertEqual(api.count, 0)
        self.assertIn("set the environment variable ANTHROPIC_API_KEY", run.out["reason"])
        run = self.main(sid="j22b", VALIDATION_GATE_JUDGE="openai-compatible",
                        VALIDATION_GATE_OPENAI_BASE_URL=api.url)
        self.assertErrorBlock(run, "no_model")

    def test_J_23_refused_connection(self):
        run = self.main(sid="j23", VALIDATION_GATE_JUDGE="anthropic", ANTHROPIC_API_KEY=KEY_A,
                        VALIDATION_GATE_ANTHROPIC_URL=H.free_port_url())
        self.assertErrorBlock(run, "not_running")

    def test_J_24_fail_open_switch_still_applies(self):
        api = self.chat_api("anthropic", "http500")
        run = self.main(sid="j24", VALIDATION_GATE_JUDGE="anthropic", ANTHROPIC_API_KEY=KEY_A,
                        VALIDATION_GATE_ANTHROPIC_URL=api.url, COMPLETION_GATE_FAIL_CLOSED="0")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(self.verdict()["verdict"], "ERROR")


# --- J-30..J-39: timeouts -----------------------------------------------------------------

class Timeouts(JudgeCase):
    def test_J_30_claude_cli_stall(self):
        run = self.main(sid="j30", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                        FAKE_CLAUDE_MODE="stall", VALIDATION_GATE_CLAUDE_CLI_TIMEOUT_S="3")
        H.measured("J-30", run)
        self.assertEqual(run.decision, "block")
        self.assertLess(run.wall_s, 20)
        v = self.verdict()
        self.assertEqual((v["verdict"], v["error_kind"]), ("ERROR", "timeout"))
        self.assertIn("timed out after 3s", v["reason"])
        with open(os.path.join(self.home, "claude-stall.pid")) as fh:
            pid = int(fh.read())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.2)
        else:
            self.fail("the stalled judge process was not killed")
        self.assertEqual(self.leftovers(), [], "judge dir left behind after a timeout")

    def test_J_31_api_stall(self):
        for flavor, env in (("anthropic", {"VALIDATION_GATE_JUDGE": "anthropic",
                                           "ANTHROPIC_API_KEY": KEY_A,
                                           "VALIDATION_GATE_ANTHROPIC_TIMEOUT_S": "3"}),
                            ("openai", {"VALIDATION_GATE_JUDGE": "openai-compatible",
                                        "VALIDATION_GATE_OPENAI_MODEL": "m",
                                        "VALIDATION_GATE_OPENAI_TIMEOUT_S": "3"})):
            api = self.chat_api(flavor, "stall")
            key = "VALIDATION_GATE_ANTHROPIC_URL" if flavor == "anthropic" else "VALIDATION_GATE_OPENAI_BASE_URL"
            env[key] = api.url
            run = self.main(sid="j31-" + flavor, **env)
            H.measured("J-31-" + flavor, run)
            self.assertEqual(run.decision, "block", flavor)
            self.assertLess(run.wall_s, 20, flavor)
            v = self.verdict()
            self.assertEqual((v["verdict"], v["error_kind"]), ("ERROR", "timeout"), flavor)


# --- J-40..J-49: recursion guard -------------------------------------------------------------

class Recursion(JudgeCase):
    def test_J_40_main_gate_judge_session_runs_the_gate(self):
        hook = os.path.join(self.gov, H.MAIN_GATE)
        run = self.main(sid="j40", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                        FAKE_CLAUDE_MODE="FAIL", FAKE_CLAUDE_RUN_HOOK=hook)
        self.assertEqual(run.decision, "block")
        calls = self.p_calls()
        self.assertEqual(len(calls), 1, "the gate inside the judge session judged again: %r"
                         % [(c["depth"], c.get("refused")) for c in calls])
        self.assertEqual(calls[0]["hook"]["rc"], 0)
        self.assertEqual(json.loads(calls[0]["hook"]["stdout"]), {})
        self.assertLess(calls[0]["hook"]["wall_s"], 10)
        self.assertEqual(len(H.verdict_files(self.home, "completion")), 1,
                         "the nested gate wrote a verdict")
        self.assertEqual(self.log().count("Completion language detected"), 1)

    def test_J_41_subagent_gate_judge_session_runs_the_gate(self):
        hook = os.path.join(self.gov, H.SUB_GATE)
        run = self.sub(sid="j41", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                       FAKE_CLAUDE_MODE="FAIL", FAKE_CLAUDE_RUN_HOOK=hook)
        self.assertEqual(run.decision, "block")
        calls = self.p_calls()
        self.assertEqual(len(calls), 1, "the subagent gate inside the judge session judged again")
        self.assertEqual(json.loads(calls[0]["hook"]["stdout"]), {})
        self.assertEqual(len(H.verdict_files(self.home, "subagent")), 1)

    def test_J_42_guard_set_means_no_judging(self):
        srv = self.ollama("FAIL")
        run = self.main(srv.url, sid="j42m", VALIDATION_GATE_IN_JUDGE="1")
        self.assertEqual((run.decision, srv.count), ("pass", 0))
        run = self.sub(srv.url, sid="j42s", VALIDATION_GATE_IN_JUDGE="1", SUBAGENT_GATE_FAIL_CLOSED="1")
        self.assertEqual((run.decision, srv.count), ("pass", 0))
        # Non-vacuity: without the guard the same runs are judged and blocked.
        self.assertEqual(self.main(srv.url, sid="j42n").decision, "block")
        self.assertEqual(srv.count, 1)

    def test_J_43_guard_is_not_a_config_key(self):
        srv = self.ollama("FAIL")
        cfg = os.path.join(self.home, ".claude", "validation-gate", "config.json")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, "w") as fh:
            json.dump({"VALIDATION_GATE_IN_JUDGE": "1"}, fh)
        os.chmod(cfg, 0o600)
        run = self.main(srv.url, sid="j43")
        self.assertJudgedBlock(run, srv)


# --- J-50..J-59: keys never leak -------------------------------------------------------------

class EnvStrippedLauncher(JudgeCase):
    """The verifier's VERDICT-3 scenario: a hardened launcher runs hooks under `env -i`,
    the judge is pinned to claude-cli in validation-gate.json next to the gates, and the
    judge session runs the gate as a Stop/SubagentStop hook."""

    def scenario(self, gate, runner, sid):
        cfg = os.path.join(self.gov, "validation-gate.json")
        with open(cfg, "w") as fh:
            json.dump({"VALIDATION_GATE_JUDGE": "claude-cli"}, fh)
        os.chmod(cfg, 0o644)
        root = darwin_user_temp() or os.path.realpath("/tmp")
        run = runner(sid=sid, VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                     FAKE_CLAUDE_MODE="FAIL", FAKE_CLAUDE_RUN_HOOK=os.path.join(self.gov, gate),
                     FAKE_CLAUDE_HOOK_ENV_I="1", TMPDIR=root)
        self.assertEqual(run.decision, "block")
        calls = self.p_calls()
        self.assertEqual(len(calls), 1, "nested judge calls through env -i: %r"
                         % [(c["depth"], c.get("refused")) for c in calls])
        hook = calls[0]["hook"]
        self.assertEqual((hook["rc"], json.loads(hook["stdout"])), (0, {}))
        self.assertEqual(os.path.dirname(calls[0]["cwd"]), root)
        self.assertFalse(os.path.exists(calls[0]["cwd"]), "judge dir left behind")
        return calls[0]

    def test_J_44_main_gate_env_i(self):
        self.scenario(H.MAIN_GATE, self.main, "j44")
        self.assertEqual(len(H.verdict_files(self.home, "completion")), 1)

    def test_J_44b_subagent_gate_env_i(self):
        self.scenario(H.SUB_GATE, self.sub, "j44b")
        self.assertEqual(len(H.verdict_files(self.home, "subagent")), 1)


class SpoofedJudgeDir(JudgeCase):
    """A judge dir only counts when an ancestor gate made it, in a system temp dir."""

    def judge_dir(self, parent, name="vg-judge-spoof", marker="valid", pid=None):
        d = os.path.join(parent, name)
        os.makedirs(d, mode=0o700)
        m = os.path.join(d, MARKER)
        text = "%d %s\n" % (os.getpid() if pid is None else pid, "ab" * 16)
        if marker == "symlink":
            real = os.path.join(self.home, "real-marker")
            with open(real, "w") as fh:
                fh.write(text)
            os.chmod(real, 0o600)
            os.symlink(real, m)
        elif marker is not None:
            with open(m, "w") as fh:
                fh.write(text)
            os.chmod(m, 0o644 if marker == "0644" else 0o600)
        return d

    def gate(self, gate, cwd, sid, proc_cwd=None):
        srv = self.ollama("FAIL")
        env = self.env(srv.url, TMPDIR=self.tmpdir)
        tp = self.transcript(sid)
        if gate == H.MAIN_GATE:
            payload = H.main_payload(sid, tp, H.PROSE)
        else:
            payload = H.sub_payload(sid, tp, tp, H.PROSE)
            env["SUBAGENT_GATE_FAIL_CLOSED"] = "1"
        if cwd is not None:
            payload["cwd"] = cwd
        argv = H.gate_cmd(self.home, self.gov, gate)
        rc, out, err, _ = H.run_process(argv, env, proc_cwd or self.home, json.dumps(payload))
        self.assertEqual(rc, 0, err[-400:])
        return json.loads(out), srv

    def assertJudged(self, cwd, sid, proc_cwd=None):
        for gate in (H.MAIN_GATE, H.SUB_GATE):
            out, srv = self.gate(gate, cwd, sid + gate[:3], proc_cwd)
            self.assertEqual((out.get("decision"), srv.count), ("block", 1),
                             "%s: a spoofed judge dir bypassed the gate" % gate)

    def assertBypassed(self, cwd, sid, proc_cwd=None):
        for gate in (H.MAIN_GATE, H.SUB_GATE):
            out, srv = self.gate(gate, cwd, sid + gate[:3], proc_cwd)
            self.assertEqual((out, srv.count), ({}, 0), "%s: a real judge dir was judged" % gate)

    def test_J_45_named_vg_judge_outside_temp(self):
        proj = os.path.join(self.home, "projects")
        os.makedirs(proj)
        self.assertJudged(self.judge_dir(proj, "vg-judge-x"), "j45")

    def test_J_46_in_temp_without_marker(self):
        self.assertJudged(self.judge_dir(self.tmpdir, marker=None), "j46")

    def test_J_47_symlinked_marker(self):
        self.assertJudged(self.judge_dir(self.tmpdir, marker="symlink"), "j47")

    def test_J_48_marker_wrong_mode(self):
        self.assertJudged(self.judge_dir(self.tmpdir, marker="0644"), "j48")

    def test_J_49_marker_pid_not_an_ancestor(self):
        self.assertJudged(self.judge_dir(self.tmpdir, pid=1), "j49")

    def test_J_49b_wrong_name_prefix(self):
        self.assertJudged(self.judge_dir(self.tmpdir, name="judge-vg-x"), "j49b")

    def test_J_49c_marker_naming_a_non_gate_ancestor_is_judged(self):
        # The forgery a judged session can do itself: a well-formed dir in TMPDIR whose
        # 0600 marker names a live ancestor of the hook (here the test process, standing
        # in for the claude process). The ancestor is not a gate, so the claim is judged,
        # as payload cwd and as own cwd. (This dir passed through before 0.3.11.)
        d = self.judge_dir(self.tmpdir)
        self.assertJudged(d, "j49c")
        self.assertJudged(None, "j49d", proc_cwd=d)

    def test_J_49e_marker_nonce_must_match_the_held_nonce(self):
        # Under a real gate ancestor a marker still fails when the nonce the starting
        # gate handed down differs from the marker's; unit level, ancestry stubbed.
        d = self.judge_dir(self.tmpdir)
        body = ("import json, os; g._ancestor_pids = lambda *a: {%d}; "
                "g._pid_is_gate = lambda pid: True; r = [g.judge_dir_marked(%r)]; "
                "os.environ[g.JUDGE_NONCE_ENV] = 'cd' * 16; r.append(g.judge_dir_marked(%r)); "
                "os.environ[g.JUDGE_NONCE_ENV] = 'ab' * 16; r.append(g.judge_dir_marked(%r)); "
                "g._ancestor_pids = lambda *a: None; r.append(g.judge_dir_marked(%r)); "
                "g._ancestor_pids = lambda *a: {%d}; g._pid_is_gate = lambda pid: False; "
                "r.append(g.judge_dir_marked(%r)); print(json.dumps(r))"
                % (os.getpid(), d, d, d, d, os.getpid(), d))
        rc, out, err, _ = H.run_process(
            [H.PY, "-s", "-c", self.gate_code("completion_claim_gate", body)],
            {"HOME": self.home, "PATH": "/usr/bin:/bin", "TMPDIR": self.tmpdir}, self.home)
        self.assertEqual(rc, 0, err[-400:])
        # gate ancestor, no held nonce | wrong nonce | right nonce | ancestry unreadable |
        # ancestor that is not a gate
        self.assertEqual(json.loads(out), [True, False, True, False, False])

    def test_J_49f_pid_is_gate_reads_the_command_line(self):
        # This process is `python -c ...`: not a gate. A child started as a gate script is.
        body = ("import json, os, subprocess, sys; "
                "p = subprocess.Popen([sys.executable, '-s', os.path.join(%r, 'completion_claim_gate.py')], "
                "stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
                "import time; time.sleep(0.5); "
                "r = [g._pid_is_gate(os.getpid()), g._pid_is_gate(p.pid), g._pid_is_gate(1)]; "
                "p.stdin.close(); p.wait(); print(json.dumps(r))" % self.gov)
        rc, out, err, _ = H.run_process(
            [H.PY, "-s", "-c", self.gate_code("completion_claim_gate", body)],
            {"HOME": self.home, "PATH": "/usr/bin:/bin", "TMPDIR": self.tmpdir}, self.home)
        self.assertEqual(rc, 0, err[-400:])
        self.assertEqual(json.loads(out), [False, True, False])


class LongClaim(JudgeCase):
    """A claim past the first 8,000 characters reaches the judge (it was cut off before)."""

    FILLER = "Here is the plan for the next step, item by item. "   # no completion language
    TAIL = "Everything is fixed, deployed and verified."

    def long_message(self):
        body = self.FILLER * 200
        self.assertGreater(len(body), 9000)
        return body + self.TAIL

    def test_J_70_claim_at_the_end_reaches_the_judge(self):
        msg = self.long_message()
        for runner, sid in ((self.main, "j70m"), (self.sub, "j70s")):
            before = len(self.p_calls())
            run = runner(sid=sid, message=msg, VALIDATION_GATE_JUDGE="claude-cli",
                         PATH=self.cli_path(), FAKE_CLAUDE_MODE="FAIL",
                         SUBAGENT_GATE_FAIL_CLOSED="1")
            self.assertEqual(run.decision, "block", sid)
            calls = self.p_calls()[before:]
            self.assertEqual(len(calls), 1, sid)
            prompt = calls[0]["stdin"]
            self.assertIn(self.TAIL, prompt, "%s: the claim at the end never reached the judge" % sid)
            self.assertIn(msg[:200], prompt, "%s: the head of the message is gone" % sid)
            self.assertRegex(prompt, r"\[\.\.\. \d+ characters omitted by the gate \.\.\.\]")
            self.assertLess(len(prompt), len(msg) + 6000, "%s: the excerpt is not bounded" % sid)
            # The excerpt sits inside the per-call nonce fences like any other claim.
            fences = NONCE_RE.findall(prompt)
            self.assertGreaterEqual(len(fences), 4, sid)
            end_fence = re.search(r"<<<[0-9a-f]{16}_END>>>", prompt)
            self.assertLess(prompt.index(self.TAIL), end_fence.start(), sid)

    def test_J_71_excerpt_unit(self):
        body = ("import json; F = %r; "
                "mid = F * 100 + 'The migration is deployed now. ' + F * 120; "
                "e = g.claim_excerpt(mid); short = 'All done.'; "
                "big = ('done. ' * 4000); eb = g.claim_excerpt(big); "
                "t = g.entry_excerpt('h' * 700 + 'x' * 2000 + 'TAILEND'); "
                "print(json.dumps([len(mid), len(e), 'is deployed now' in e, e.startswith(mid[:2400]), "
                "e.endswith(mid[-2400:]), g.claim_excerpt(short) == short, len(eb) <= 8000 + 400, "
                "t.endswith('TAILEND'), t.startswith('h' * 600), len(t) < 1100]))" % self.FILLER)
        rc, out, err, _ = H.run_process(
            [H.PY, "-s", "-c", self.gate_code("completion_claim_gate", body)],
            {"HOME": self.home, "PATH": "/usr/bin:/bin"}, self.home)
        self.assertEqual(rc, 0, err[-400:])
        r = json.loads(out)
        self.assertGreater(r[0], 9000)
        self.assertLessEqual(r[1], 8000 + 200)
        self.assertEqual(r[2:], [True] * 8)

    def test_J_72_tail_of_final_transcript_entry_is_kept(self):
        import tempfile  # noqa: PLC0415
        entry = {"type": "assistant", "message": {"content": "p" * 3000 + " exit code 0 TRANSCRIPT-TAIL"}}
        fd, path = tempfile.mkstemp(dir=self.home, suffix=".jsonl")
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(entry) + "\n")
        for module in ("completion_claim_gate", "subagent_completion_gate"):
            body = "print(g.read_transcript_tail(%r))" % path
            rc, out, err, _ = H.run_process(
                [H.PY, "-s", "-c", self.gate_code(module, body)],
                {"HOME": self.home, "PATH": "/usr/bin:/bin"}, self.home)
            self.assertEqual(rc, 0, err[-400:])
            self.assertIn("TRANSCRIPT-TAIL", out, module)
            self.assertLess(len(out), 1200, module)

    def test_J_73_head_and_tail_of_an_oversized_transcript_entry_are_kept(self):
        # One entry larger than the 8 MiB the vendored core reads from the transcript's end.
        import tempfile  # noqa: PLC0415
        big = {"type": "user", "message": {"role": "user", "content":
               "OVERSIZED-HEAD " + "p" * (9 * 1024 * 1024) + " OVERSIZED-TAIL"}}
        last = {"type": "assistant", "message": {"role": "assistant", "content": "LAST-ENTRY"}}
        fd, path = tempfile.mkstemp(dir=self.home, suffix=".jsonl")
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps(big) + "\n" + json.dumps(last) + "\n")
        for module in ("completion_claim_gate", "subagent_completion_gate"):
            with self.subTest(module=module):
                body = "print(g.read_transcript_tail(%r))" % path
                rc, out, err, _ = H.run_process(
                    [H.PY, "-s", "-c", self.gate_code(module, body)],
                    {"HOME": self.home, "PATH": "/usr/bin:/bin"}, self.home)
                self.assertEqual(rc, 0, err[-400:])
                self.assertIn("OVERSIZED-HEAD", out)
                self.assertIn("OVERSIZED-TAIL", out)
                self.assertIn("LAST-ENTRY", out)
                self.assertLess(len(out), 1400)


class EnvIUserFill(JudgeCase):
    """The real CLI finds no login without USER (VERDICT-4): `env -i HOME PATH claude auth
    status --json` says loggedIn false; with USER it is true. The fake CLI reproduces that."""

    def run_env_i(self, sid, judge):
        import pwd  # noqa: PLC0415
        cfg = os.path.join(self.gov, "validation-gate.json")
        with open(cfg, "w") as fh:
            # A refused OLLAMA_URL keeps `auto` off the real local Ollama (hermetic, H-01).
            json.dump({"VALIDATION_GATE_JUDGE": judge, "OLLAMA_URL": H.free_port_url()}, fh)
        os.chmod(cfg, 0o644)
        # Exactly what a hardened launcher passes: HOME and PATH (the FAKE_ knobs only steer
        # the fixture). No USER, no LOGNAME, no TMPDIR; OLLAMA_URL comes from the config file.
        env = {"HOME": self.home, "PATH": self.cli_path(), "FAKE_CLAUDE_MODE": "FAIL",
               "FAKE_CLAUDE_REQUIRE_USER": "1"}
        payload = H.main_payload(sid, self.transcript(sid), H.PROSE)
        run = H.run_gate(self.home, self.gov, H.MAIN_GATE, payload, env, "plain")
        return run, pwd.getpwuid(os.getuid()).pw_name

    def assertUserFilled(self, calls, name):
        for c in calls:
            self.assertEqual((c["user"], c["logname"]), (name, name), "USER/LOGNAME not filled")
        # The judge environment the gate builds from {HOME, PATH}: exactly those plus the
        # guard and USER/LOGNAME. (Checked at the source: /usr/bin/python3, the fixture's
        # interpreter, adds SDKROOT, CPATH and friends to its own environment.)
        # The interpreter and macOS add LC_CTYPE / __CF_USER_TEXT_ENCODING to the process
        # itself, so compare with that process's own environment: the gate may ADD only
        # the guard and USER/LOGNAME.
        code = self.gate_code("completion_claim_gate", "import json, os; print(json.dumps("
                              "[sorted(os.environ), sorted(g._judge_child_env())]))")
        rc, out, err, _ = H.run_process([H.PY, "-s", "-c", code],
                                        {"HOME": self.home, "PATH": "/usr/bin:/bin"}, self.home)
        self.assertEqual(rc, 0, err[-300:])
        own, judge = (set(x) for x in json.loads(out))
        self.assertEqual(judge - own, {"VALIDATION_GATE_IN_JUDGE", "USER", "LOGNAME"})
        self.assertLessEqual(own - {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}, {"HOME", "PATH"})

    def test_J_60_claude_cli_under_env_i(self):
        run, name = self.run_env_i("j60", "claude-cli")
        self.assertEqual(run.decision, "block")
        v = self.verdict()
        self.assertEqual((v["verdict"], v["backend"]), ("FAIL", "claude-cli"),
                         "the judge did not log in under env -i: %r" % v.get("reason"))
        self.assertEqual(len(self.p_calls()), 1)
        self.assertUserFilled(self.calls(), name)

    def test_J_61_auto_finds_the_login_under_env_i(self):
        run, name = self.run_env_i("j61", "auto")
        self.assertEqual(run.decision, "block")
        self.assertEqual([c["argv"][:2] for c in self.calls()], [["auth", "status"], ["-p", "--model"]])
        self.assertEqual(self.verdict()["backend"], "claude-cli")
        self.assertUserFilled(self.calls(), name)


class NoKeyLeak(JudgeCase):
    def assertNoLeak(self, run, *keys):
        for key in keys:
            self.assertNotIn(key, run.stdout)
            self.assertNotIn(key, run.stderr)
            self.assertEqual(H.files_containing(self.home, key), [],
                             "the key was written to disk")

    def test_J_50_anthropic(self):
        runs = {}
        for mode in ("PASS", "FAIL", "http401", "http500", "garbage"):
            api = self.chat_api("anthropic", mode)
            runs[mode] = self.main(sid="j50-" + mode, VALIDATION_GATE_JUDGE="anthropic",
                                   VALIDATION_GATE_ANTHROPIC_URL=api.url, ANTHROPIC_API_KEY=KEY_A)
            self.assertEqual(api.requests[0]["headers"]["x-api-key"], KEY_A)  # it was really sent
            self.assertNoLeak(runs[mode], KEY_A)
        self.assertIn("rejected the key in ANTHROPIC_API_KEY", runs["http401"].out["reason"])

    def test_J_51_openai(self):
        for mode in ("FAIL", "http401", "http500"):
            api = self.chat_api("openai", mode)
            run = self.main(sid="j51-" + mode, VALIDATION_GATE_JUDGE="openai-compatible",
                            VALIDATION_GATE_OPENAI_BASE_URL=api.url, VALIDATION_GATE_OPENAI_MODEL="m",
                            VALIDATION_GATE_OPENAI_KEY_ENV="VG_TEST_KEY", VG_TEST_KEY=KEY_O)
            self.assertNoLeak(run, KEY_O)
        self.assertEqual(self.verdict()["error_kind"], "other")

    def test_J_52_auto_and_claude_cli(self):
        api = self.chat_api("anthropic", "http401")
        run = self.main(sid="j52a", VALIDATION_GATE_JUDGE="auto", PATH="/usr/bin:/bin",
                        VALIDATION_GATE_ALLOW_METERED="1", VALIDATION_GATE_ANTHROPIC_URL=api.url,
                        ANTHROPIC_API_KEY=KEY_A)
        self.assertEqual(run.decision, "block")
        self.assertNoLeak(run, KEY_A)
        run = self.main(sid="j52b", VALIDATION_GATE_JUDGE="claude-cli", PATH=self.cli_path(),
                        FAKE_CLAUDE_MODE="FAIL", ANTHROPIC_API_KEY=KEY_A, VG_TEST_KEY=KEY_O,
                        VALIDATION_GATE_OPENAI_KEY_ENV="VG_TEST_KEY")
        self.assertNoLeak(run, KEY_A, KEY_O)
        self.assertEqual(self.p_calls()[0]["env_names"], [], "a key variable reached the claude CLI")


if __name__ == "__main__":
    unittest.main()
