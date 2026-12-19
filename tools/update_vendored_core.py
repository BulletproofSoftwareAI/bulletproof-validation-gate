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
what was copied. Nothing outside vendor/ is touched.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--core", required=True, help="a bulletproof-core checkout")
    args = ap.parse_args(argv)
    core = os.path.abspath(args.core)
    if git(core, "status", "--porcelain"):
        print("refusing: %s has uncommitted changes" % core, file=sys.stderr)
        return 1
    commit = git(core, "rev-parse", "HEAD")
    record = {"source": SOURCE, "commit": commit, "files": {}}
    for rel in FILES + (LICENSE_NAME,):
        src = os.path.join(core, "LICENSE") if rel == LICENSE_NAME else os.path.join(core, "src", rel)
        dst = os.path.join(VENDOR, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        record["files"][rel] = sha256(dst)
    with open(os.path.join(VENDOR, "VENDORED.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("vendored %d files from %s at %s" % (len(record["files"]), SOURCE, commit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
