"""M-*: every registration this repo ships still covers the gates' code-constant bounds,
and the plugin manifests agree with each other.

Hook `timeout` values are SECONDS (code.claude.com/docs/en/hooks, "Common fields":
"timeout | no | Seconds before canceling ... Defaults: 600 for command"). A Stop hook
killed at its timeout emits nothing, which Claude Code treats as a pass, so a
registration shorter than HOOK_BUDGET_S would silently pass the turns the judge flagged.

M-01/M-02 check hooks/hooks.json (the plugin install) and settings.snippet.json (the
manual install). M-03 checks a managed-settings registration of the gates, when this
machine has one (read-only; it is skipped with a reason otherwise). M-04 checks that
plugin.json and marketplace.json carry the same version (one release, one number).
M-01/M-02 also cap the SHIPPED timeouts at the gate's own bound plus SHIPPED_MARGIN_MAX_S:
a registration far above the bound only lengthens how long a stuck gate can hold the
user (0.2.0 shipped SubagentStop 600 against a 300 s watchdog). M-05 checks that
install.sh and the docs state the same shipped values as hooks/hooks.json.
The constants come from the gate copies, imported in a child process under a temp HOME.
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

HOOKS_JSON = os.path.join(H.REPO_DIR, "hooks", "hooks.json")
SNIPPET = os.path.join(H.REPO_DIR, "settings.snippet.json")
PLUGIN_JSON = os.path.join(H.REPO_DIR, ".claude-plugin", "plugin.json")
MARKETPLACE_JSON = os.path.join(H.REPO_DIR, ".claude-plugin", "marketplace.json")
MANAGED = os.environ.get("VALIDATION_GATE_MANAGED_SETTINGS",
                         "/Library/Application Support/ClaudeCode/managed-settings.json")
COMMAND_DEFAULT_TIMEOUT_S = 600  # hook docs: command hooks default to 600 s
SHIPPED_MARGIN_MAX_S = 60  # a shipped timeout may exceed the gate's own bound by at most this
INSTALL_SH = os.path.join(H.REPO_DIR, "install.sh")
INSTALL_MD = os.path.join(H.REPO_DIR, "docs", "INSTALL.md")
ADMIN_MD = os.path.join(H.REPO_DIR, "docs", "ADMINISTRATOR.md")


def gate_constants():
    home = H.make_home()
    try:
        gov = H.build_gov_dir(home)
        code = ("import sys, json; sys.dont_write_bytecode = True; sys.path.insert(0, %r); "
                "import completion_claim_gate as m, subagent_completion_gate as s; "
                "print(json.dumps({'HOOK_BUDGET_S': m.HOOK_BUDGET_S, "
                "'SUBAGENT_HOOK_BOUND_S': s.SUBAGENT_HOOK_BOUND_S}))" % gov)
        proc = subprocess.run([H.PY, "-I", "-c", code], capture_output=True, text=True, timeout=30,
                              env={"HOME": home, "PATH": "/usr/bin:/bin",
                                   "OLLAMA_URL": H.free_port_url()})
        if proc.returncode != 0:
            raise AssertionError("could not import the gate copies: %s" % proc.stderr[-400:])
        return json.loads(proc.stdout)
    finally:
        shutil.rmtree(home, True)


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def hooks_for(data, event, needle):
    out = []
    for block in data.get("hooks", {}).get(event, []):
        for hook in block.get("hooks", []):
            if needle in hook.get("command", ""):
                out.append(hook)
    return out


class HookRegistration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.consts = gate_constants()

    def check(self, data, where):
        stop = hooks_for(data, "Stop", "completion_claim_gate.py")
        self.assertEqual(len(stop), 1, "%s: expected exactly one Stop registration" % where)
        self.assertIn("timeout", stop[0], "%s: the Stop entry must state its timeout" % where)
        self.assertGreaterEqual(stop[0]["timeout"], self.consts["HOOK_BUDGET_S"], where)
        self.assertLess(stop[0]["timeout"], 3600, "%s: Stop timeout looks like milliseconds" % where)
        sub = hooks_for(data, "SubagentStop", "subagent_completion_gate.py")
        self.assertEqual(len(sub), 1, "%s: expected exactly one SubagentStop registration" % where)
        effective = sub[0].get("timeout", COMMAND_DEFAULT_TIMEOUT_S)
        self.assertGreaterEqual(effective, self.consts["SUBAGENT_HOOK_BOUND_S"], where)
        self.assertLess(effective, 3600, "%s: SubagentStop timeout looks like milliseconds" % where)

    def check_shipped(self, data, where):
        """Shipped registrations: no more than SHIPPED_MARGIN_MAX_S above each gate's bound."""
        stop = hooks_for(data, "Stop", "completion_claim_gate.py")[0]["timeout"]
        sub = hooks_for(data, "SubagentStop", "subagent_completion_gate.py")[0]
        self.assertIn("timeout", sub, "%s: the SubagentStop entry must state its timeout "
                      "(the %d s default is far above the watchdog)" % (where, COMMAND_DEFAULT_TIMEOUT_S))
        self.assertLessEqual(stop, self.consts["HOOK_BUDGET_S"] + SHIPPED_MARGIN_MAX_S, where)
        self.assertLessEqual(sub["timeout"], self.consts["SUBAGENT_HOOK_BOUND_S"] + SHIPPED_MARGIN_MAX_S,
                             "%s: SubagentStop timeout %s is far above the %s s watchdog"
                             % (where, sub["timeout"], self.consts["SUBAGENT_HOOK_BOUND_S"]))

    def test_M_01(self):
        data = load(HOOKS_JSON)
        self.check(data, "hooks/hooks.json")
        self.check_shipped(data, "hooks/hooks.json")
        for event in ("Stop", "SubagentStop"):
            for block in data["hooks"][event]:
                for hook in block["hooks"]:
                    self.assertIn("${CLAUDE_PLUGIN_ROOT}", hook["command"],
                                  "plugin hooks must resolve the gate inside the plugin")

    def test_M_02(self):
        self.check(load(SNIPPET), "settings.snippet.json")
        self.check_shipped(load(SNIPPET), "settings.snippet.json")

    def test_M_03(self):
        if not os.path.isfile(MANAGED):
            self.skipTest("no managed settings file at %s" % MANAGED)
        data = load(MANAGED)
        if not hooks_for(data, "Stop", "completion_claim_gate.py"):
            self.skipTest("managed settings do not register this gate")
        self.check(data, MANAGED)

    def test_M_04(self):
        plugin = load(PLUGIN_JSON)
        market = load(MARKETPLACE_JSON)
        entries = [p for p in market["plugins"] if p["name"] == plugin["name"]]
        self.assertEqual(len(entries), 1, "marketplace.json must list the plugin once")
        self.assertEqual(entries[0]["version"], plugin["version"])
        with open(os.path.join(H.REPO_DIR, "CHANGELOG.md"), encoding="utf-8") as fh:
            self.assertIn("## %s " % plugin["version"], fh.read(),
                          "CHANGELOG.md has no entry for the released version")

    def test_M_05(self):
        data = load(HOOKS_JSON)
        stop = hooks_for(data, "Stop", "completion_claim_gate.py")[0]["timeout"]
        sub = hooks_for(data, "SubagentStop", "subagent_completion_gate.py")[0]["timeout"]
        snippet = load(SNIPPET)
        self.assertEqual(hooks_for(snippet, "Stop", "completion_claim_gate.py")[0]["timeout"], stop)
        self.assertEqual(hooks_for(snippet, "SubagentStop", "subagent_completion_gate.py")[0]["timeout"],
                         sub)
        with open(INSTALL_SH, encoding="utf-8") as fh:
            printed = [int(n) for n in re.findall(r'"timeout":\s*(\d+)', fh.read())]
        self.assertEqual(printed, [stop, sub], "install.sh prints other timeouts than hooks/hooks.json")
        with open(INSTALL_MD, encoding="utf-8") as fh:
            self.assertIn("(`%d` for `Stop`, `%d` for `SubagentStop`)" % (stop, sub), fh.read(),
                          "docs/INSTALL.md states other shipped timeouts")
        with open(ADMIN_MD, encoding="utf-8") as fh:
            self.assertIn("(the shipped values are %d and %d" % (stop, sub), fh.read(),
                          "docs/ADMINISTRATOR.md states other shipped timeouts")


if __name__ == "__main__":
    unittest.main()
