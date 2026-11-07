#!/usr/bin/python3 -I
"""Fake notifier (stands in for a VALIDATION_GATE_NOTIFY executable).

Called as: <cmd> <level> <subject> <body>. Appends
{"t", "subject", "lock"} to $HOME/notify.log and exits 0. The body is never
written, and nothing is sent anywhere.
"""
import fcntl
import json
import os
import sys
import time


def probe_lock(home):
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
    subject = sys.argv[2] if len(sys.argv) > 2 else ""
    rec = {"t": time.time(), "subject": subject, "lock": probe_lock(home)}
    with open(os.path.join(home, "notify.log"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
