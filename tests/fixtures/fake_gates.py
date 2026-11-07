"""Fake _vendor/harness/gates.py (F2 pre-registered gates).

verify(session_id) returns the JSON object in $HOME/fake-gates.json when that
file exists, else "no gates declared".
"""
import json
import os


def verify(session_id):
    path = os.path.join(os.environ.get("HOME", ""), "fake-gates.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    return {"declared": 0, "all_passed": True, "tampered": [], "unmet": []}
