"""U-01..U-07: tools/update_vendored_core.py replaces vendor/ completely or not at all.

Each test runs the tool on a temporary repository directory and a temporary core
checkout. git's answers are faked; everything else, the renames included, is real.
"""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _harness as H  # noqa: E402

COMMIT = "c" * 40


def _load_tool():
    spec = importlib.util.spec_from_file_location(
        "update_vendored_core", os.path.join(H.REPO_DIR, "tools", "update_vendored_core.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tree(root):
    """{relative path: bytes} of every file under root."""
    found = {}
    for current, _, names in os.walk(root):
        for name in names:
            path = os.path.join(current, name)
            with open(path, "rb") as fh:
                found[os.path.relpath(path, root)] = fh.read()
    return found


class Refresh(unittest.TestCase):
    def setUp(self):
        base = os.path.realpath(tempfile.mkdtemp(prefix="gate-vendor-refresh-"))
        self.addCleanup(shutil.rmtree, base, True)
        self.repo = os.path.join(base, "repo")
        self.core = os.path.join(base, "core")
        self.vendor = os.path.join(self.repo, "vendor")
        self.tool = _load_tool()
        self.sources = {rel: os.path.join(self.core, "src", rel) for rel in self.tool.FILES}
        self.sources[self.tool.LICENSE_NAME] = os.path.join(self.core, "LICENSE")
        for rel, src in self.sources.items():
            for path, text in ((src, "new "), (os.path.join(self.vendor, rel), "old ")):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text + rel)
        with open(os.path.join(self.vendor, "VENDORED.json"), "w", encoding="utf-8") as fh:
            fh.write("old record")
        self.before = _tree(self.vendor)
        self.git = {"status": "", "rev-parse": COMMIT}
        for name, value in (("REPO", self.repo), ("VENDOR", self.vendor),
                            ("git", lambda core, *args: self.git[args[0]])):
            patch = mock.patch.object(self.tool, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def refresh(self):
        """(exit code, stderr) of one run."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = self.tool.main(["--core", self.core])
        return rc, err.getvalue()

    def assertPreviousCopyIntact(self):
        self.assertEqual(_tree(self.vendor), self.before)
        self.assertEqual(os.listdir(self.repo), ["vendor"], "staging files were left behind")

    def test_U_01_a_refresh_installs_exactly_the_new_file_set(self):
        rc, err = self.refresh()
        self.assertEqual((rc, err), (0, ""))
        after = _tree(self.vendor)
        record = json.loads(after.pop("VENDORED.json"))
        self.assertEqual(after, {rel: ("new " + rel).encode() for rel in self.sources})
        self.assertEqual(record["commit"], COMMIT)
        self.assertEqual(set(record["files"]), set(self.sources))
        for rel, digest in record["files"].items():
            self.assertEqual(self.tool.sha256(os.path.join(self.vendor, rel)), digest, rel)
        self.assertEqual(os.listdir(self.repo), ["vendor"])
        # Readable by the same users as any new directory, not only by the one who ran it.
        plain = os.path.join(self.core, "plain")
        os.mkdir(plain)
        self.assertEqual(os.stat(self.vendor).st_mode, os.stat(plain).st_mode)

    def test_U_02_a_failed_fetch_keeps_the_previous_copy(self):
        os.remove(self.sources[self.tool.FILES[-1]])   # the files before it copy fine
        try:
            rc, err = self.refresh()
        except OSError as exc:
            rc, err = 1, str(exc)
        self.assertPreviousCopyIntact()
        self.assertEqual(rc, 1)
        self.assertIn("vendor/ is unchanged", err)

    def test_U_03_a_bad_copy_fails_verification_and_keeps_the_previous_copy(self):
        real = shutil.copyfile

        def truncating(src, dst):
            real(src, dst)
            if dst.endswith("done_check.py"):
                os.truncate(dst, 3)

        with mock.patch.object(self.tool.shutil, "copyfile", truncating):
            rc, err = self.refresh()
        self.assertPreviousCopyIntact()
        self.assertEqual(rc, 1)
        self.assertIn("done_check.py was not copied correctly; vendor/ is unchanged", err)

    def test_U_04_a_checkout_that_changes_during_the_copy_keeps_the_previous_copy(self):
        real = shutil.copyfile
        for key, value in (("status", " M src/x.py"), ("rev-parse", "d" * 40)):
            with self.subTest(changed=key):
                self.git = {"status": "", "rev-parse": COMMIT}

                def changing(src, dst):
                    real(src, dst)
                    self.git[key] = value

                with mock.patch.object(self.tool.shutil, "copyfile", changing):
                    rc, err = self.refresh()
                self.assertPreviousCopyIntact()
                self.assertEqual(rc, 1)
                self.assertIn("the checkout changed during the copy", err)

    def test_U_05_a_failure_at_either_rename_keeps_the_previous_copy(self):
        real = os.rename
        for failing in (1, 2):
            for error in (OSError("disk trouble"), KeyboardInterrupt()):
                with self.subTest(rename=failing, error=type(error).__name__):
                    calls = []

                    def rename(src, dst):
                        calls.append(dst)
                        if len(calls) == failing:
                            raise error
                        real(src, dst)

                    with mock.patch.object(self.tool.os, "rename", rename):
                        if isinstance(error, KeyboardInterrupt):
                            with self.assertRaises(KeyboardInterrupt):
                                self.refresh()
                        else:
                            rc, err = self.refresh()
                            self.assertEqual(rc, 1)
                            self.assertIn("disk trouble; vendor/ is unchanged", err)
                    self.assertPreviousCopyIntact()

    def test_U_06_a_swap_that_cannot_be_undone_keeps_and_names_the_previous_copy(self):
        real = os.rename
        calls = []

        def rename(src, dst):
            calls.append(dst)
            if len(calls) > 1:
                raise OSError("disk trouble")
            real(src, dst)

        with mock.patch.object(self.tool.os, "rename", rename):
            rc, err = self.refresh()
        self.assertEqual(rc, 1)
        previous = calls[0]
        self.assertIn("the previous copy is %s" % previous, err)
        self.assertEqual(_tree(previous), self.before)

    def test_U_07_a_first_refresh_needs_no_previous_copy(self):
        shutil.rmtree(self.vendor)
        self.assertEqual(self.refresh(), (0, ""))
        self.assertEqual(set(_tree(self.vendor)), set(self.sources) | {"VENDORED.json"})


if __name__ == "__main__":
    unittest.main()
