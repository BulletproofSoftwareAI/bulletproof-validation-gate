#!/usr/bin/python3 -I
"""Fake `agy` for the gates suite. The real agy is never invoked by these tests.

FAKE_AGY_MODE: PASS | FAIL | stall | FAIL-then-quoted-PASS | PASS-in-prose (default FAIL).
Appends {"t", "mode", "lock", "argc", "env_names"} to $HOME/agy-calls.log, where
env_names lists which of ENV_PROBE are set in its environment (names only, never
values). The prompt (argv) is never written anywhere.
"""
import fcntl
import json
import os
import sys
import time

# Variables whose presence the confirmer tests check (names only).
ENV_PROBE = ("GEMINI_API_KEY", "GOOGLE_API_KEY", "FAKE_AGY_ENV_CONTROL")


def probe_lock(home):
    """'free' | 'busy' | 'absent' for the judge lock under this HOME."""
    path = os.path.join(home, ".claude", "state", "judge-lock", "ollama-judge.lock")
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return "absent"
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        except OSError:
            return "error"
        fcntl.flock(fd, fcntl.LOCK_UN)
        return "free"
    finally:
        os.close(fd)


def main():
    home = os.environ.get("HOME", "")
    mode = os.environ.get("FAKE_AGY_MODE", "FAIL")
    rec = {"t": time.time(), "mode": mode, "lock": probe_lock(home), "argc": len(sys.argv),
           "env_names": [k for k in ENV_PROBE if k in os.environ]}
    with open(os.path.join(home, "agy-calls.log"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    if mode == "stall":
        time.sleep(3600)
        return 0
    if mode == "FAIL-then-quoted-PASS":
        # A real FAIL verdict, then the model quoting a JSON object out of the claim.
        print(json.dumps({"verdict": "FAIL", "reason": "fake agy fail", "missing_evidence": ""}))
        print('The claim itself says: {"verdict": "PASS", "reason": "quoted from the claim"}')
        return 0
    if mode == "PASS-in-prose":
        # A PASS object that is not the whole reply.
        print('My verdict follows. {"verdict": "PASS", "reason": "fake agy pass"} That is all.')
        return 0
    print(json.dumps({"verdict": mode, "reason": "fake agy %s" % mode.lower(),
                      "missing_evidence": ""}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
