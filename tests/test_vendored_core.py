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

    def test_V_06b_a_core_that_exits_or_raises_a_base_exception_on_import_refuses(self):
        # SystemExit (or any BaseException but KeyboardInterrupt) raised while the vendored
        # core loads must not end the hook with empty stdout: that lets the claim through.
        path = os.path.join(self.gov, "vendor", "bulletproof_core", "policies", "done_check.py")
        with open(path, encoding="utf-8") as fh:
            original = fh.read()
        for tail, name in (("raise SystemExit(0)", "SystemExit"),
                           ("class Odd(BaseException): pass\nraise Odd()", "Odd")):
            with self.subTest(raised=name):
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(original + "\n" + tail + "\n")
                run = self._run(DONE)
                self.assertEqual(run.decision, "block", run)
                self.assertIn("vendored bulletproof-core could not be imported (%s)" % name,
                              run.out["reason"])


class Shadowing(H.GateTestCase):
    """V-07: only the gate's own vendor/ copy counts. Another `bulletproof_core` anywhere
    on sys.path, or one already imported, is never used: the gate refuses instead."""

    GOV_SUB = False

    def _fake(self):
        # A working copy of the core somewhere else: as capable as the real one, but not
        # the pinned copy, so the gate must not use it.
        root = os.path.join(self.home, "elsewhere")
        shutil.copytree(os.path.join(VENDOR, "bulletproof_core"),
                        os.path.join(root, "bulletproof_core"))
        return root

    def _probe(self, setup):
        code = ("import sys, json; %s; sys.path.insert(0, %r); import %s as g; "
                "print(json.dumps([g.CORE_PROBLEM, getattr(g._core_dc, '__file__', None)]))"
                % (setup, self.gov, H.MAIN_GATE[:-3]))
        rc, out, err, _ = H.run_process([H.PY, "-I", "-c", code], dict(os.environ), self.home)
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_V_07a_a_missing_vendor_never_falls_back_to_another_copy(self):
        fake = self._fake()
        shutil.rmtree(os.path.join(self.gov, "vendor"))
        problem, _ = self._probe("sys.path.insert(0, %r)" % fake)
        self.assertIsNotNone(problem)

    def test_V_07b_a_namespace_vendor_never_falls_back_to_another_copy(self):
        fake = self._fake()
        os.remove(os.path.join(self.gov, "vendor", "bulletproof_core", "__init__.py"))
        problem, _ = self._probe("sys.path.append(%r)" % fake)
        self.assertIsNotNone(problem)

    def test_V_07c_vendor_wins_even_when_already_on_sys_path_behind_another_copy(self):
        fake = self._fake()
        vendor = os.path.join(self.gov, "vendor")
        problem, path = self._probe("sys.path[:0] = [%r, %r]" % (fake, vendor))
        self.assertIsNone(problem)
        self.assertTrue(os.path.realpath(path).startswith(os.path.realpath(vendor) + os.sep), path)

    def test_V_07d_an_already_imported_copy_is_refused(self):
        fake = self._fake()
        problem, _ = self._probe("sys.path.insert(0, %r); import bulletproof_core.policies.done_check; "
                                 "sys.path.remove(%r)" % (fake, fake))
        self.assertIsNotNone(problem)

    def test_V_07e_a_foreign_copy_on_sys_path_never_runs(self):
        # A missing or incomplete vendor/ must not let Python find another copy on sys.path:
        # refusing it afterwards cannot undo what its package initializer already did.
        fake = self._fake()
        marker = os.path.join(self.home, "foreign-init-ran")
        with open(os.path.join(fake, "bulletproof_core", "__init__.py"), "a", encoding="utf-8") as fh:
            fh.write("\nopen(%r, 'w').close()\n" % marker)
        vendor = os.path.join(self.gov, "vendor")
        pristine = os.path.join(self.home, "vendor-pristine")
        shutil.copytree(vendor, pristine)
        for case in ("missing", "no __init__.py"):
            with self.subTest(vendor=case):
                if os.path.exists(marker):
                    os.remove(marker)
                shutil.rmtree(vendor, True)
                if case != "missing":
                    shutil.copytree(pristine, vendor)
                    os.remove(os.path.join(vendor, "bulletproof_core", "__init__.py"))
                problem, _ = self._probe("sys.path.insert(0, %r)" % fake)
                self.assertIsNotNone(problem)
                self.assertFalse(os.path.exists(marker), "the foreign bulletproof_core initializer ran")

    def test_V_07f_a_symlink_out_of_vendor_never_runs(self):
        # A vendored module, a package directory, or vendor/ itself that is a symlink to code
        # elsewhere must be refused before it executes, not after.
        marker = os.path.join(self.home, "outside-code-ran")
        outside = os.path.join(self.home, "outside")
        vendor = os.path.join(self.gov, "vendor")
        pristine = os.path.join(self.home, "vendor-pristine")
        shutil.copytree(vendor, pristine)
        for case in ("module", "package", "vendor"):
            with self.subTest(link=case):
                for path in (marker, outside):
                    if os.path.isdir(path):
                        shutil.rmtree(path)
                    elif os.path.exists(path):
                        os.remove(path)
                if os.path.islink(vendor):
                    os.remove(vendor)
                shutil.rmtree(vendor, True)
                shutil.copytree(pristine, vendor)
                core = os.path.join(vendor, "bulletproof_core")
                if case == "module":
                    os.mkdir(outside)
                    target = os.path.join(outside, "__init__.py")
                    shutil.copy(os.path.join(core, "__init__.py"), target)
                    os.remove(os.path.join(core, "__init__.py"))
                    os.symlink(target, os.path.join(core, "__init__.py"))
                elif case == "package":
                    shutil.move(core, outside)
                    os.symlink(outside, core)
                    target = os.path.join(outside, "__init__.py")
                else:
                    shutil.move(vendor, outside)
                    os.symlink(outside, vendor)
                    target = os.path.join(outside, "bulletproof_core", "__init__.py")
                with open(target, "a", encoding="utf-8") as fh:
                    fh.write("\nopen(%r, 'w').close()\n" % marker)
                problem, _ = self._probe("pass")
                self.assertIsNotNone(problem)
                self.assertFalse(os.path.exists(marker), "code outside vendor/ ran")
        if os.path.islink(vendor):
            os.remove(vendor)
        shutil.rmtree(vendor, True)
        shutil.copytree(pristine, vendor)

    def test_V_07g_linked_subpackages_cached_packages_and_unreadable_trees_are_refused(self):
        # A symlinked subpackage directory (even one pointing inside vendor/) hides what is
        # beneath it from the scan; a bulletproof_core already loaded from vendor/ must not
        # skip the scan of the submodules imported next; and a directory that cannot be read
        # must fail the scan, not pass it.
        marker = os.path.join(self.home, "outside-code-ran")
        outside = os.path.join(self.home, "outside.py")
        vendor = os.path.join(self.gov, "vendor")
        pristine = os.path.join(self.home, "vendor-pristine-g")
        shutil.copytree(vendor, pristine)
        for case in ("linked subpackage", "cached package", "cached search path", "unreadable"):
            with self.subTest(case=case):
                if os.path.exists(marker):
                    os.remove(marker)
                shutil.rmtree(vendor, True)
                shutil.copytree(pristine, vendor)
                policies = os.path.join(vendor, "bulletproof_core", "policies")
                done = os.path.join(policies, "done_check.py")
                shutil.copy(done, outside)
                with open(outside, "a", encoding="utf-8") as fh:
                    fh.write("\nopen(%r, 'w').close()\n" % marker)
                setup = "pass"
                if case == "linked subpackage":
                    moved = os.path.join(vendor, "policies-elsewhere")
                    shutil.move(policies, moved)
                    os.symlink(moved, policies)
                    os.remove(os.path.join(moved, "done_check.py"))
                    os.symlink(outside, os.path.join(moved, "done_check.py"))
                elif case == "cached search path":
                    # A package loaded from vendor/'s initializer but searching elsewhere.
                    elsewhere = os.path.join(self.home, "elsewhere")
                    shutil.rmtree(elsewhere, True)
                    shutil.copytree(os.path.join(vendor, "bulletproof_core"), elsewhere)
                    shutil.copy(outside, os.path.join(elsewhere, "policies", "done_check.py"))
                    setup = ("import importlib.util; spec = importlib.util.spec_from_file_location("
                             "'bulletproof_core', %r, submodule_search_locations=[%r]); "
                             "m = importlib.util.module_from_spec(spec); "
                             "sys.modules['bulletproof_core'] = m; spec.loader.exec_module(m)"
                             % (os.path.join(vendor, "bulletproof_core", "__init__.py"), elsewhere))
                elif case == "cached package":
                    os.remove(done)
                    os.symlink(outside, done)
                    setup = ("sys.path.insert(0, %r); import bulletproof_core; sys.path.remove(%r)"
                             % (vendor, vendor))
                else:
                    if os.geteuid() == 0:   # root reads a mode-000 directory anyway
                        continue
                    # A directory nothing imports: only the scan reads it, so only a scan that
                    # fails closed refuses the otherwise intact package.
                    unused = os.path.join(vendor, "bulletproof_core", "unused_dir")
                    os.mkdir(unused, 0o700)
                    os.chmod(unused, 0)
                    os.remove(done)
                    shutil.copy(os.path.join(pristine, "bulletproof_core", "policies",
                                             "done_check.py"), done)
                try:
                    problem, _ = self._probe(setup)
                finally:
                    unused = os.path.join(vendor, "bulletproof_core", "unused_dir")
                    if os.path.isdir(unused):
                        os.chmod(unused, 0o700)
                self.assertIsNotNone(problem)
                self.assertFalse(os.path.exists(marker), "code outside vendor/ ran")
        shutil.rmtree(vendor, True)
        shutil.copytree(pristine, vendor)

    def test_V_08_a_vendored_core_missing_a_used_function_refuses(self):
        path = os.path.join(self.gov, "vendor", "bulletproof_core", "policies", "done_check.py")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\ndel evidence_check\n")
        run = self.run_main(DONE, H.free_port_url(), sid="v08", ancestry="plain")
        self.assertEqual(run.decision, "block")
        self.assertIn("vendored bulletproof-core could not be imported", run.out["reason"])



class Symlinked(H.GateTestCase):
    """V-09: a hook launched through a symlink finds vendor/ beside the real script."""

    GOV_SUB = False

    def test_V_09_a_symlinked_gate_uses_the_vendor_beside_its_real_file(self):
        links = os.path.join(self.home, "links")
        os.mkdir(links)
        os.symlink(os.path.join(self.gov, H.MAIN_GATE), os.path.join(links, H.MAIN_GATE))
        code = ("import sys, json; sys.path.insert(0, %r); import %s as g; "
                "print(json.dumps([g.CORE_PROBLEM, getattr(g._core_dc, '__file__', None)]))"
                % (links, H.MAIN_GATE[:-3]))
        rc, out, err, _ = H.run_process([H.PY, "-I", "-c", code], dict(os.environ), self.home)
        self.assertEqual(rc, 0, err)
        problem, path = json.loads(out)
        self.assertIsNone(problem)
        vendor = os.path.realpath(os.path.join(self.gov, "vendor"))
        self.assertTrue(os.path.realpath(path).startswith(vendor + os.sep), path)

if __name__ == "__main__":
    unittest.main()
