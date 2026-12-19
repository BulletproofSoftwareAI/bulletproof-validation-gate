"""S-*: static contract of the shipped gates (including S-02/S-03/S-04/S-06 and
S-14/S-15/S-16).

Before 0.2.0 several of these compared the copies under development with an
operator's deployed hooks. In this repository the shipped files ARE the source,
so those checks pin the contract here instead: the configuration surface (S-02),
the stop_chain.py hash (S-08), the prefilter and own-block signatures (S-09),
the helpers both gates must share verbatim (S-10) and the fail-closed default (S-12).
"""
import sys

sys.dont_write_bytecode = True

import ast  # noqa: E402
import glob  # noqa: E402
import hashlib  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

NEW_MAIN = os.path.join(H.GATES_DIR, H.MAIN_GATE)
NEW_SUB = os.path.join(H.GATES_DIR, H.SUB_GATE)
# The done-check's decision logic: bulletproof-core, vendored (tests/test_vendored_core.py).
CORE_VENDOR = os.path.join(H.GATES_DIR, "vendor")
CORE_DC = os.path.join(CORE_VENDOR, "bulletproof_core", "policies", "done_check.py")
README = os.path.join(H.REPO_DIR, "README.md")

# Every helper on the budget / lock / skip path (readback section 1.1 / 1.2).
# None may read the environment or the config file.
NEW_MAIN_HELPERS = (
    "_fmt_s", "_Deadline", "_verifier_error_block_text", "_log_nonblocking", "_on_backstop",
    "_arm_backstop", "_disarm_backstop", "classify_verifier_exception", "_LockResult",
    "_errname", "_open_trusted_lock", "_judge_lock", "_strict_json_payload",
    "_prose_envelope_code", "_libsystem", "_proc_bsdinfo", "_procargs2", "_parse_procargs2",
    "_is_claude", "_argv_has_print_flag", "_claude_ancestor_has_print_flag",
    "_scan_transcript_entrypoints", "_evaluate_json_skip", "_skip_record_landed",
    "_record_json_skip", "_pid_argv", "_pid_is_gate",
)
CORE_DC_HELPERS = ("claim_excerpt", "entry_excerpt")   # moved to the core, same rule
NEW_SUB_HELPERS = ("_log_nonblocking", "_on_watchdog", "_arm_watchdog", "_disarm_watchdog")

# The whole configuration surface. Adding a knob means adding it here AND to the
# README configuration table (S-02 checks both).
MAIN_ENV_ONLY = {"CLAUDE_CONFIG_DIR", "VALIDATION_GATE_CONFIG", "COMPLETION_GATE_SKIP_HEADLESS",
                 "VALIDATION_GATE_IN_JUDGE", "VALIDATION_GATE_JUDGE_NONCE"}
MAIN_SETTINGS = {
    "VALIDATION_GATE_STATE_DIR", "VALIDATION_GATE_VERDICT_DIR", "VALIDATION_GATE_LOG",
    "VALIDATION_GATE_NOTIFY", "OLLAMA_URL", "OLLAMA_VERIFIER_MODEL", "OLLAMA_VERIFIER_TIMEOUT_S",
    "COMPLETION_GATE_FAIL_CLOSED", "VALIDATION_GATE_STRICT", "OLLAMA_VERIFIER_KEEP_ALIVE",
    "GEMINI_VERIFIER_CMD", "GEMINI_VERIFIER_TIMEOUT_S", "GEMINI_VERIFIER_CONFIRM",
    # judge backends (0.3.0)
    "VALIDATION_GATE_JUDGE", "VALIDATION_GATE_ALLOW_METERED",
    "VALIDATION_GATE_CLAUDE_CLI_CMD", "VALIDATION_GATE_CLAUDE_CLI_MODEL",
    "VALIDATION_GATE_CLAUDE_CLI_TIMEOUT_S", "VALIDATION_GATE_ANTHROPIC_URL",
    "VALIDATION_GATE_ANTHROPIC_MODEL", "VALIDATION_GATE_ANTHROPIC_KEY_ENV",
    "VALIDATION_GATE_ANTHROPIC_TIMEOUT_S", "VALIDATION_GATE_OPENAI_BASE_URL",
    "VALIDATION_GATE_OPENAI_MODEL", "VALIDATION_GATE_OPENAI_KEY_ENV",
    "VALIDATION_GATE_OPENAI_TIMEOUT_S",
    "VALIDATION_GATE_MAIN",  # the main gate's mode: on, shadow or off
}
SUB_ENV_ONLY = {"CLAUDE_CONFIG_DIR", "VALIDATION_GATE_CONFIG", "VALIDATION_GATE_IN_JUDGE"}
SUB_SETTINGS = {
    "VALIDATION_GATE_STATE_DIR", "VALIDATION_GATE_SUBAGENT_VERDICT_DIR",
    "VALIDATION_GATE_SUBAGENT_LOG", "OLLAMA_URL", "SUBAGENT_GATE_MODEL", "OLLAMA_VERIFIER_MODEL",
    "SUBAGENT_GATE_TIMEOUT_S", "OLLAMA_VERIFIER_KEEP_ALIVE", "SUBAGENT_GATE_FAIL_CLOSED",
    "SUBAGENT_GATE_DISABLED", "SUBAGENT_GATE_SKIP_TYPES", "VALIDATION_GATE_JUDGE",
}

# stop_chain.py is canonical here and vendored elsewhere: any edit must update this pin
# (and the CHANGELOG) on purpose.
STOP_CHAIN_SHA256 = "cf5cdcead60096344135c97b1c4d4f0280ad25c33c84feee3a9f8e182189e9a4"

COMPLETION_PATTERNS = [
    r"\bdone\b",
    r"\bfixed\b",
    r"\bresolved\b",
    r"\bcomplete[d]?\b",
    r"\ball set\b",
    r"\bworking\b",
    r"\bdeployed\b",
    r"\bin place\b",
    r"\bshould (?:resolve|work|fix)\b",
    r"\bthis closes?\b",
    r"\bup and running\b",
    r"\bgood to go\b",
    r"\bready (?:to|for)\b",
    r"\bverified\b",
]
OWN_SIGNATURES = [
    "COMPLETION-CLAIM GATE refused this turn's done-claim",
    "COMPLETION-CLAIM GATE could not verify this turn's done-claim",
    "PRE-REGISTERED GATE NOT MET",
]
FAIL_CLOSED_SEGMENT = '''FAIL_CLOSED_ON_VERIFIER_ERROR = _setting(
    "COMPLETION_GATE_FAIL_CLOSED", _setting("VALIDATION_GATE_STRICT", "1")
).lower() not in ("0", "false", "no", "off")'''
SUB_FAIL_CLOSED_SEGMENT = '''FAIL_CLOSED_ON_VERIFIER_ERROR = _setting(
    "SUBAGENT_GATE_FAIL_CLOSED", "0"
).lower() not in ("0", "false", "no", "off", "")'''


def read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def tree(path):
    return ast.parse(read(path), filename=path)


def top_def(t, name):
    for node in t.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return node
    raise AssertionError("no top-level definition %s" % name)


def calls(node):
    """(lineno, col, dotted-name) of every call inside node, in source order."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name):
                name = f.id
            elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                name = "%s.%s" % (f.value.id, f.attr)
            elif isinstance(f, ast.Attribute):
                name = "?." + f.attr
            else:
                name = "?"
            out.append((n.lineno, n.col_offset, name, n))
    return sorted(out, key=lambda x: (x[0], x[1]))


def attr_names(node):
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def env_names(text):
    pats = [r"os\.(?:environ(?:\.get)?|getenv)\(\s*[\"']([A-Z0-9_]+)[\"']",
            r"os\.environ\[\s*[\"']([A-Z0-9_]+)[\"']\s*\]"]
    names = set()
    for p in pats:
        names.update(re.findall(p, text))
    return names


def setting_names(text):
    return set(re.findall(r"_setting\(\s*[\"']([A-Z0-9_]+)[\"']", text))


def module_value(t, name):
    for node in t.body:
        if (isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == name):
            return node
    raise AssertionError("no %s" % name)


class StaticContract(unittest.TestCase):
    maxDiff = None

    def test_S_01(self):
        t = tree(NEW_MAIN)
        lit = {}
        for node in t.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Constant)):
                lit[node.targets[0].id] = node.value.value
        self.assertEqual(lit.get("HOOK_BUDGET_S"), 90)
        self.assertGreaterEqual(lit.get("SAFETY_MARGIN_S", 0), 10)
        self.assertEqual(lit.get("BACKSTOP_LEAD_S"), 3)
        for line in read(NEW_MAIN).splitlines():
            self.assertFalse("HOOK_BUDGET_S" in line and ("environ" in line or "_setting" in line), line)

    def test_S_02(self):
        readme = read(README)
        for path, env_only, settings in ((NEW_MAIN, MAIN_ENV_ONLY, MAIN_SETTINGS),
                                         (NEW_SUB, SUB_ENV_ONLY, SUB_SETTINGS)):
            text = read(path)
            name = os.path.basename(path)
            self.assertEqual(env_names(text), env_only, name)
            self.assertEqual(setting_names(text), settings, name)
            for knob in sorted(env_only | settings):
                self.assertTrue("`%s`" % knob in readme,
                                "%s (read by %s) is not documented in README.md" % (knob, name))

    def test_S_03(self):
        t = tree(NEW_MAIN)
        for name in ("_open_trusted_lock", "_judge_lock"):
            node = top_def(t, name)
            attrs = attr_names(node)
            for bad in ("lockf", "F_SETLK", "O_TRUNC"):
                self.assertNotIn(bad, attrs, "%s uses %s" % (name, bad))
            self.assertNotIn("os.write", [c[2] for c in calls(node)], "%s writes the lock" % name)
        self.assertIn("LOCK_NB", attr_names(top_def(t, "_judge_lock")))

    def test_S_04(self):
        # The token list is assembled from fragments so this file never carries the tokens itself.
        tokens = ["TO" + "DO", "FIX" + "ME", "X" + "XX"]
        rx = re.compile(r"\b(%s)\b" % "|".join(tokens))
        files = (glob.glob(os.path.join(H.GATES_DIR, "*.py"))
                 + glob.glob(os.path.join(H.TESTS_DIR, "**", "*.py"), recursive=True)
                 + [os.path.join(H.REPO_DIR, "install.sh")])
        for path in files:
            self.assertTrue(os.path.isfile(path), "missing %s" % path)
            for i, line in enumerate(read(path).splitlines(), 1):
                self.assertIsNone(rx.search(line), "%s:%d" % (os.path.relpath(path, H.REPO_DIR), i))

    def test_S_05(self):
        text = read(NEW_SUB)
        for sym in ("_evaluate_json_skip", "SKIP_NONINTERACTIVE", "_scan_transcript_entrypoints"):
            self.assertNotIn(sym, text)

    def test_S_06(self):
        text = read(NEW_MAIN)
        self.assertNotIn("The budget is therefore 35000 SECONDS", text)
        comments = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("#")]
        self.assertTrue(any('"timeout": 90' in c for c in comments),
                        'no comment line names the "timeout": 90 registration')

    def test_S_07(self):
        for path, disarm, arm in ((NEW_MAIN, "_disarm_backstop", "_arm_backstop"),
                                  (NEW_SUB, "_disarm_watchdog", "_arm_watchdog")):
            t = tree(path)
            for fn in ("emit_pass_through", "emit_block"):
                first = top_def(t, fn).body[0]
                self.assertIsInstance(first, ast.Expr)
                self.assertEqual(first.value.func.id, disarm, "%s:%s" % (path, fn))
            first = top_def(t, "main").body[0]
            self.assertIsInstance(first, ast.Expr)
            self.assertEqual(first.value.func.id, arm)
            if arm == "_arm_backstop":
                self.assertEqual([a.id for a in first.value.args], ["_MAIN_DL"])
            else:
                self.assertEqual(first.value.args, [])

    def test_S_08(self):
        with open(os.path.join(H.GATES_DIR, H.STOP_CHAIN), "rb") as fh:
            got = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(got, STOP_CHAIN_SHA256,
                         "stop_chain.py changed: it is vendored by other gates -- update the pin, "
                         "the CHANGELOG, and re-vendor the copies")

    def test_S_09(self):
        t = tree(NEW_MAIN)
        self.assertEqual(ast.literal_eval(module_value(tree(CORE_DC), "COMPLETION_PATTERNS").value),
                         COMPLETION_PATTERNS)
        self.assertEqual(ast.literal_eval(module_value(t, "OWN_SIGNATURES").value), OWN_SIGNATURES)

    def test_S_10(self):
        mt, st = read(NEW_MAIN), read(NEW_SUB)
        mtree, stree = ast.parse(mt), ast.parse(st)
        # Shared verbatim: the config loader (the subagent gate must work without the
        # main gate) and the private-write / logging idioms.
        for name in ("_claude_dir", "_read_config_file", "_config_values", "_load_config",
                     "_load_admin_locks", "_setting", "_write_private", "_one_line", "log",
                     "_log_nonblocking"):
            self.assertEqual(ast.get_source_segment(st, top_def(stree, name)),
                             ast.get_source_segment(mt, top_def(mtree, name)), name)
        for name in ("CONFIG_BASENAME", "CONFIG_MAX_BYTES", "CONFIG_LOCK_ALIASES",
                     "_LOG_LINE_BREAKS"):
            self.assertEqual(ast.get_source_segment(st, module_value(stree, name)),
                             ast.get_source_segment(mt, module_value(mtree, name)), name)
        # Both prompts fence the judged text with a per-call nonce and declare it data.
        ct = read(CORE_DC)
        prompt_src = ast.get_source_segment(ct, top_def(ast.parse(ct), "build_prompt"))
        sub_src = ast.get_source_segment(st, top_def(stree, "call_verifier"))
        for src in (prompt_src, sub_src):
            self.assertIn("secrets.token_hex(8)", src)
            self.assertIn("DATA UNDER REVIEW", src)
            self.assertIn("{begin}", src)
            self.assertIn("{end}", src)
        self.assertIn("Do NOT confirm — disprove.", prompt_src)
        self.assertIn("STEP 0 — IS THERE A CLAIM AT ALL?", prompt_src)
        self.assertIn("Only STEP 3 can produce FAIL.", sub_src)

    def test_S_11(self):
        allowed = {"contextlib", "errno", "fcntl", "hashlib", "json", "os", "re", "secrets",
                   "signal", "socket", "stat", "subprocess", "sys", "time", "urllib.error",
                   "importlib.util",  # loads the vendored core from vendor/ only
                   "urllib.request", "datetime", "pathlib", "__future__", "emit", "stop_chain",
                   "unicodedata",  # stdlib; URL redaction judges the NFKC form (0.3.4)
                   # the vendored bulletproof-core (vendor/, pinned by VENDORED.json)
                   "bulletproof_core.adapters", "bulletproof_core.adapters.claude_code_transcript",
                   "bulletproof_core.policies", "bulletproof_core.policies.done_check"}
        t = tree(NEW_MAIN)
        found = set()
        stack = list(t.body)
        while stack:
            node = stack.pop()
            if isinstance(node, ast.Import):
                found.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                found.add(node.module)
            elif isinstance(node, ast.Try):
                stack.extend(node.body)
        self.assertTrue(found <= allowed, sorted(found - allowed))
        shipped = sorted(os.path.basename(p) for p in glob.glob(os.path.join(H.GATES_DIR, "*.py")))
        # intent_judge.py (log-only intent judge) imports the main gate; the gates never import it.
        self.assertEqual(shipped, sorted([H.MAIN_GATE, H.SUB_GATE, H.STOP_CHAIN, "intent_judge.py"]))
        for gate in (NEW_MAIN, NEW_SUB):
            self.assertNotIn("intent_judge", read(gate), "%s must not depend on the preview judge" % gate)

    def test_S_12(self):
        self.assertEqual(ast.get_source_segment(read(NEW_MAIN), module_value(tree(NEW_MAIN),
                                                "FAIL_CLOSED_ON_VERIFIER_ERROR")),
                         FAIL_CLOSED_SEGMENT)
        self.assertEqual(ast.get_source_segment(read(NEW_SUB), module_value(tree(NEW_SUB),
                                                "FAIL_CLOSED_ON_VERIFIER_ERROR")),
                         SUB_FAIL_CLOSED_SEGMENT)

    def test_S_13(self):
        home = H.make_home()
        try:
            with self.assertRaises(AssertionError):
                H.gate_env(home, "http://127.0.0.1:11434/api/generate")
            with self.assertRaises(AssertionError):
                H.gate_env(home, H.free_port_url(), GEMINI_VERIFIER_CMD="agy")
            with self.assertRaises(AssertionError):
                H.gate_env(home, "http://local" + "host:9/api/generate")
            env = H.gate_env(home, H.free_port_url())
            self.assertEqual(env["GEMINI_VERIFIER_CMD"], H.FAKE_AGY)
            self.assertNotIn("GEMINI_VERIFIER_CONFIRM", env, "tests must run the package default")
            self.assertNotIn("VALIDATION_GATE_NOTIFY", env, "tests must run the package default")
        finally:
            os.rmdir(home)

    def test_S_14(self):
        forbidden = {"log", "_write_private", "print", "fire_notify", "_emit_event"}
        for path, handler in ((NEW_MAIN, "_on_backstop"), (NEW_SUB, "_on_watchdog")):
            t = tree(path)
            hc = calls(top_def(t, handler))
            names = [c[2] for c in hc]
            self.assertFalse(forbidden & set(names), "%s calls %s" % (handler, forbidden & set(names)))
            self.assertNotIn("os.open", names, "%s opens a file itself" % handler)
            self.assertIn("os._exit", names)
            first_write = next(c for c in hc if c[2] == "os.write")
            first_log = next(c for c in hc if c[2] == "_log_nonblocking")
            self.assertLess((first_write[0], first_write[1]), (first_log[0], first_log[1]),
                            "%s logs before writing the decision" % handler)
            exit_call = [n for n in ast.walk(top_def(t, handler)) if isinstance(n, ast.Try)]
            self.assertTrue(any("os._exit" in [c[2] for c in calls(ast.Module(body=tr.finalbody,
                                                                          type_ignores=[]))]
                                for tr in exit_call), "%s: os._exit is not in a finally" % handler)
            lnb = calls(top_def(t, "_log_nonblocking"))
            opens = [c for c in lnb if c[2] == "os.open"]
            self.assertEqual(len(opens), 1, "_log_nonblocking must open exactly once")
            flags = attr_names(opens[0][3].args[1])
            self.assertIn("O_NONBLOCK", flags)
            self.assertIn("O_NOFOLLOW", flags)
            self.assertNotIn("O_CREAT", flags)

    def test_S_16(self):
        # log() can block (a FIFO log), so nothing inside a `with _judge_lock(...)`
        # body may call it; the notes are logged after the lock is released.
        for path in (NEW_MAIN, NEW_SUB):
            withs = [n for n in ast.walk(tree(path)) if isinstance(n, ast.With)
                     and any(isinstance(i.context_expr, ast.Call)
                             and getattr(i.context_expr.func, "id", "") == "_judge_lock"
                             for i in n.items)]
            self.assertEqual(len(withs), 1, path)
            inner = calls(ast.Module(body=withs[0].body, type_ignores=[]))
            names = {c[2] for c in inner}
            self.assertFalse(names & {"log", "_write_private", "print", "fire_notify"},
                             "%s logs inside the judge lock: %s" % (os.path.basename(path), sorted(names)))
        jl = top_def(tree(NEW_MAIN), "_judge_lock")
        for node in ast.walk(jl):
            if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "acquired":
                body_calls = {c[2] for c in calls(ast.Module(body=node.body, type_ignores=[]))}
                self.assertNotIn("log_fn", body_calls, "_judge_lock logs while it holds the lock")

    def test_S_15(self):
        for path, names in ((NEW_MAIN, NEW_MAIN_HELPERS), (NEW_SUB, NEW_SUB_HELPERS),
                            (CORE_DC, CORE_DC_HELPERS)):
            t = tree(path)
            for name in names:
                node = top_def(t, name)
                idents = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | attr_names(node)
                self.assertFalse({"environ", "getenv", "_setting", "_CONFIG"} & idents,
                                 "%s reads the environment or the config file" % name)


if __name__ == "__main__":
    unittest.main()
