"""Run one gate's main() IN-PROCESS with process spawning and sockets instrumented.

Usage: python3 _inprocess_driver.py <gov dir> <module> <payload json file> <report file>

Every way the gate could start a process (subprocess.Popen, os.system, os.posix_spawn,
os.posix_spawnp, os.exec*) is replaced by a recorder that refuses to run anything, and
every socket connect is recorded (and then performed, so the fake Ollama still answers).
The gate's stdout decision and both records are written to <report file> as JSON.
Used by test_privacy_defaults.py to prove what the gates do and do not reach.
"""
import sys

sys.dont_write_bytecode = True

import io  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import subprocess  # noqa: E402

GOV, MODULE, PAYLOAD, REPORT = sys.argv[1:5]
spawns = []
connects = []


class _RefusedPopen:
    def __init__(self, args, *a, **kw):
        spawns.append({"via": "subprocess.Popen", "argv0": os.path.basename(str(
            args[0] if isinstance(args, (list, tuple)) and args else args))})
        raise FileNotFoundError("process spawning is disabled in this test")


def _refuse(name):
    def _r(*args, **kwargs):
        spawns.append({"via": name, "argv0": os.path.basename(str(args[0])) if args else ""})
        raise OSError("process spawning is disabled in this test")
    return _r


subprocess.Popen = _RefusedPopen
for _name in ("system", "posix_spawn", "posix_spawnp", "execv", "execve", "execvp", "execvpe"):
    if hasattr(os, _name):
        setattr(os, _name, _refuse("os." + _name))

_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex


def _connect(self, address):
    connects.append(list(address) if isinstance(address, tuple) else str(address))
    return _real_connect(self, address)


def _connect_ex(self, address):
    connects.append(list(address) if isinstance(address, tuple) else str(address))
    return _real_connect_ex(self, address)


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex

sys.path.insert(0, GOV)
with open(PAYLOAD, encoding="utf-8") as fh:
    sys.stdin = io.StringIO(fh.read())
out = io.StringIO()
real_stdout = sys.stdout
sys.stdout = out
code = None
try:
    mod = __import__(MODULE)
    mod.main()
except SystemExit as e:
    code = e.code
finally:
    sys.stdout = real_stdout
    try:
        mod._disarm_backstop()  # main gate
    except Exception:
        pass
    try:
        mod._disarm_watchdog()  # subagent gate
    except Exception:
        pass

with open(REPORT, "w", encoding="utf-8") as fh:
    json.dump({"exit": code, "stdout": out.getvalue(), "spawns": spawns, "connects": connects}, fh)
