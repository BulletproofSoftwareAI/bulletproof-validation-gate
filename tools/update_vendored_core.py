#!/usr/bin/env python3
"""Refresh vendor/bulletproof_core from a bulletproof-core checkout.

validation-gate's done-check logic is bulletproof-core's `done_check` policy, vendored:
the gate runs on Claude Code's own python3 with nothing installed, so it ships the
modules it needs next to itself instead of depending on pip. This copies exactly those
modules (FILES) and the core's LICENSE, and writes vendor/VENDORED.json with the source
commit and each file's sha256. tests/test_vendored_core.py fails if a vendored file
differs from that record.

    python3 tools/update_vendored_core.py --core <bulletproof-core checkout>

The checkout must be clean (no uncommitted changes), so the recorded commit is exactly
what was copied. The new vendor/ is built and verified in a temporary directory beside the old
one, then swapped in whole, so a refresh that fails leaves the previous copy in place. If
the process is killed between the two renames of the swap, the previous copy is in
.vendor-refresh-*/previous. Nothing else is touched.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENDOR = os.path.join(REPO, "vendor")
SOURCE = "https://github.com/BulletproofSoftwareAI/bulletproof-core"
# What the done-check imports, and nothing else.
FILES = (
    "bulletproof_core/__init__.py",
    "bulletproof_core/events.py",
    "bulletproof_core/verdict.py",
    "bulletproof_core/policies/__init__.py",
    "bulletproof_core/policies/base.py",
    "bulletproof_core/policies/done_check.py",
    "bulletproof_core/adapters/__init__.py",
    "bulletproof_core/adapters/claude_code.py",
    "bulletproof_core/adapters/claude_code_transcript.py",
)
LICENSE_NAME = "bulletproof_core/LICENSE"


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def git(core, *args):
    return subprocess.run(["git", "-C", core] + list(args), capture_output=True, text=True,
                          check=True).stdout.strip()


def stage(core, commit, new):
    """Copy the file set into the directory `new` and write its VENDORED.json."""
    record = {"source": SOURCE, "commit": commit, "files": {}}
    for rel in FILES + (LICENSE_NAME,):
        src = os.path.join(core, "LICENSE") if rel == LICENSE_NAME else os.path.join(core, "src", rel)
        dst = os.path.join(new, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        record["files"][rel] = sha256(src)
    with open(os.path.join(new, "VENDORED.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")


def verify(core, commit, new):
    """Raise ValueError unless `new` holds exactly the file set, each file matches the
    staged VENDORED.json, and the checkout is still clean at `commit`. Returns the record."""
    with open(os.path.join(new, "VENDORED.json"), encoding="utf-8") as fh:
        record = json.load(fh)
    staged = {os.path.relpath(os.path.join(root, name), new)
              for root, _, names in os.walk(new) for name in names}
    if staged != set(FILES) | {LICENSE_NAME, "VENDORED.json"} or \
            set(record["files"]) != staged - {"VENDORED.json"}:
        raise ValueError("the staged file set is not the expected one")
    for rel, digest in record["files"].items():
        if sha256(os.path.join(new, rel)) != digest:
            raise ValueError("%s was not copied correctly" % rel)
    if git(core, "status", "--porcelain") or git(core, "rev-parse", "HEAD") != commit:
        raise ValueError("the checkout changed during the copy")
    return record


def swap(new, previous):
    """Put `new` in place of vendor/, which moves to `previous`; undone if it fails."""
    try:
        if os.path.lexists(VENDOR):
            os.rename(VENDOR, previous)
        os.rename(new, VENDOR)
    except BaseException:   # an interrupt too
        if os.path.lexists(previous) and not os.path.lexists(VENDOR):
            os.rename(previous, VENDOR)
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--core", required=True, help="a bulletproof-core checkout")
    args = ap.parse_args(argv)
    core = os.path.abspath(args.core)
    if git(core, "status", "--porcelain"):
        print("refusing: %s has uncommitted changes" % core, file=sys.stderr)
        return 1
    commit = git(core, "rev-parse", "HEAD")
    work = tempfile.mkdtemp(prefix=".vendor-refresh-", dir=REPO)
    new, previous = os.path.join(work, "vendor"), os.path.join(work, "previous")
    try:
        stage(core, commit, new)
        record = verify(core, commit, new)
        swap(new, previous)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        kept = ("vendor/ could not be put back; the previous copy is %s" % previous
                if os.path.lexists(previous) and not os.path.lexists(VENDOR)
                else "vendor/ is unchanged")
        print("refresh failed: %s; %s" % (exc, kept), file=sys.stderr)
        return 1
    finally:
        # Never remove the only copy left.
        if os.path.lexists(VENDOR) or not os.path.lexists(previous):
            shutil.rmtree(work, ignore_errors=True)
    print("vendored %d files from %s at %s" % (len(record["files"]), SOURCE, commit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
