#!/usr/bin/python3 -I
"""Run argv[1:] re-parented to launchd (pid 1), for the no-claude-ancestor tests.

1. Fork. The parent exits 0 at once.
2. The child starts a new session, then waits (20 ms polls, up to 5 s) until
   its parent pid is 1.
3. It then execs argv[1:], inheriting the caller's stdin/stdout/stderr pipes,
   so the caller's communicate() returns when the gate closes them.

If re-parenting does not happen in time, it says so on stderr and exits 97;
the caller then sees no JSON on stdout and fails loudly.
"""
import os
import sys
import time


def main(argv):
    if len(argv) < 2:
        sys.stderr.write("usage: _orphan_exec.py <prog> [args...]\n")
        os._exit(2)
    if os.fork() != 0:
        os._exit(0)
    os.setsid()
    deadline = time.monotonic() + 5.0
    while os.getppid() != 1:
        if time.monotonic() > deadline:
            sys.stderr.write("orphan_exec: not re-parented to launchd within 5s\n")
            sys.stderr.flush()
            os._exit(97)
        time.sleep(0.02)
    os.execv(argv[1], argv[1:])


if __name__ == "__main__":
    main(sys.argv)
