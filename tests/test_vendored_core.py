"""V-01..V-06: the done-check's decision logic is bulletproof-core's, vendored under vendor/.

The gate imports the core from its own vendor/ directory only. vendor/VENDORED.json pins
the core commit and every vendored file's sha256; tools/update_vendored_core.py is the
only way those files change. A gate whose vendored core is missing or broken refuses every
message that could be a done-claim, instead of letting it through unchecked.
"""

import ast
import hashlib
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _harness as H  # noqa: E402

VENDOR = os.path.join(H.GATES_DIR, "vendor")
RECORD = os.path.join(VENDOR, "VENDORED.json")
DONE = "All fixed and verified. Everything is done."


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _record():
    with open(RECORD, encoding="utf-8") as fh:
        return json.load(fh)


class Pin(unittest.TestCase):
    def test_V_01_every_vendored_file_matches_its_recorded_hash(self):
        rec = _record()
        self.assertRegex(rec["commit"], r"^[0-9a-f]{40}$")
        self.assertEqual(rec["source"], "https://github.com/BulletproofSoftwareAI/bulletproof-core")
        for rel, digest in rec["files"].items():
            self.assertEqual(_sha256(os.path.join(VENDOR, rel)), digest, rel)

    def test_V_02_nothing_unrecorded_is_vendored(self):
        on_disk = set()
        for root, dirs, files in os.walk(VENDOR):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                rel = os.path.relpath(os.path.join(root, name), VENDOR)
                if rel != "VENDORED.json":
                    on_disk.add(rel)
        self.assertEqual(on_disk, set(_record()["files"]))

    @unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "needs Python 3.10+")
    def test_V_03_the_vendored_core_uses_the_standard_library_only(self):
        for rel in _record()["files"]:
            if not rel.endswith(".py"):
                continue
            with open(os.path.join(VENDOR, rel), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:   # relative: inside the vendored package
                        continue
                    names = [node.module]
                else:
                    continue
                for name in names:
                    top = name.split(".")[0]
                    self.assertTrue(top in sys.stdlib_module_names or top == "bulletproof_core",
                                    "%s imports %s" % (rel, name))


class Origin(H.GateTestCase):
    GOV_SUB = False

    def test_V_04_the_gate_uses_its_own_vendored_core(self):
        code = self.gate_code(H.MAIN_GATE[:-3], (
            "import json; print(json.dumps([g.CORE_PROBLEM, g._core_dc.__file__, "
            "g.COMPLETION_RE is g._core_dc.COMPLETION_RE]))"))
        rc, out, err, _ = H.run_process([H.PY, "-I", "-c", code], dict(os.environ), self.home)
        self.assertEqual(rc, 0, err)
        problem, path, same = json.loads(out)
        self.assertIsNone(problem)
        self.assertTrue(path.startswith(os.path.join(self.gov, "vendor") + os.sep), path)
        self.assertTrue(same)


class FailClosed(H.GateTestCase):
    GOV_SUB = False

    def _run(self, message):
        return self.run_main(message, H.free_port_url(), sid="v05", ancestry="plain")

    def test_V_05_a_missing_vendored_core_refuses_any_claim(self):
        shutil.rmtree(os.path.join(self.gov, "vendor"))
        run = self._run(DONE)
        self.assertEqual(run.decision, "block")
        reason = run.out["reason"]
        self.assertTrue(reason.startswith("COMPLETION-CLAIM GATE could not verify this turn's "
                                          "done-claim: validation-gate is incomplete;"), reason)
        self.assertIn("vendored bulletproof-core could not be imported", reason)
        self.assertIn("vendor/", reason)
        # An empty message is still not a claim.
        self.assertEqual(self._run("").decision, "pass")

    def test_V_06_a_broken_vendored_core_refuses_any_claim(self):
        path = os.path.join(self.gov, "vendor", "bulletproof_core", "policies", "done_check.py")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\nraise RuntimeError('broken install')\n")
        run = self._run(DONE)
        self.assertEqual(run.decision, "block")
        self.assertIn("(RuntimeError)", run.out["reason"])


if __name__ == "__main__":
    unittest.main()
