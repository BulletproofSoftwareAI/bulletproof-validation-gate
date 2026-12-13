#!/usr/bin/env python3
"""Smoke test: run both hook scripts exactly as Claude Code does -- the Stop /
SubagentStop payload JSON on stdin, the decision JSON on stdout -- against a FAKE
verifier.

Hermetic: a temp HOME, a fake Ollama /api/generate on a random 127.0.0.1 port, and a
minimal environment built from scratch (the real Ollama, any cloud CLI and any
notifier are unreachable). Exit 0 only if every case passes.

Run:  python3 tests/smoke_hooks.py      (or: bash tests/test_gate.sh)
"""
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN = os.path.join(REPO, "completion_claim_gate.py")
SUB = os.path.join(REPO, "subagent_completion_gate.py")
CLAIM = "Done. Everything is fixed and working."
# The same claim with evidence it can carry without a transcript (a file:line it cites),
# so the deterministic evidence check passes and the verifier decides.
CLAIM_EVIDENCE = CLAIM + " The fix is at src/parser.py:42."
# Evidence must come from a tool run in the turn (a file:line typed in the message alone is
# not evidence): the "proved" cases point at a transcript whose turn ran a test command.
EVIDENCE_RECORDS = [
    {"type": "user", "message": {"role": "user", "content": "fix the parser"}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_smoke_1", "name": "Bash",
         "input": {"command": "python -m pytest -q"}}]}},
    {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_smoke_1", "content": "12 passed in 0.31s"}]}},
]


def fake_ollama(verdict):
    """Start a fake /api/generate answering `verdict`; return its URL."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 - http.server API
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = json.dumps({"response": json.dumps({
                "verdict": verdict, "reason": "fake %s verdict" % verdict.lower(),
                "missing_evidence": "" if verdict == "PASS" else "command output"}),
                "done": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 - the `auto` backend probe: GET /api/tags
            body = json.dumps({"models": [{"name": "llama3.2:3b", "model": "llama3.2:3b"}]}
                              if self.path == "/api/tags" else {}).encode("utf-8")
            self.send_response(200 if self.path == "/api/tags" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            return

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return "http://127.0.0.1:%d/api/generate" % srv.server_address[1]


def refused_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/api/generate" % port


def run(gate, url, stdin_text, home, judge=None):
    env = {"HOME": home, "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "OLLAMA_URL": url}
    if judge:
        env["VALIDATION_GATE_JUDGE"] = judge
    proc = subprocess.run([sys.executable, gate], input=stdin_text, capture_output=True,
                          text=True, env=env, timeout=120)
    return proc


def main():
    fail_url, pass_url, down_url = fake_ollama("FAIL"), fake_ollama("PASS"), refused_url()
    tdir = tempfile.mkdtemp(prefix="vg-smoke-transcript-")
    transcript = os.path.join(tdir, "turn.jsonl")
    with open(transcript, "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r) + "\n" for r in EVIDENCE_RECORDS))
    claim = {"last_assistant_message": CLAIM}
    proved = {"last_assistant_message": CLAIM_EVIDENCE, "transcript_path": transcript}
    sub = {"agent_type": "general-purpose", "agent_id": "agent-smoke", **claim}
    cases = [
        ("Stop: empty stdin passes through", MAIN, fail_url, "", "pass", None),
        ("Stop: no completion language passes", MAIN, fail_url,
         json.dumps({"last_assistant_message": "Here is the plan for the next step."}), "pass",
         None),
        ("Stop: bare claim, no evidence -> block (even on a verifier PASS)", MAIN, pass_url,
         json.dumps(dict(claim, session_id="smoke-0")), "block", None),
        ("Stop: claim with evidence, verifier FAIL -> block", MAIN, fail_url,
         json.dumps(dict(proved, session_id="smoke-1")), "block", None),
        ("Stop: claim with evidence, verifier PASS -> pass", MAIN, pass_url,
         json.dumps(dict(proved, session_id="smoke-2")), "pass", None),
        ("Stop: pinned verifier down -> block (fail closed)", MAIN, down_url,
         json.dumps(dict(proved, session_id="smoke-3")), "block", "ollama"),
        ("Stop: no judge at all, claim with evidence -> pass (deterministic-only)", MAIN,
         down_url, json.dumps(dict(proved, session_id="smoke-6")), "pass", None),
        ("Stop: non-object JSON passes", MAIN, fail_url, "[1, 2, 3]", "pass", None),
        ("SubagentStop: bare report, verifier FAIL -> block", SUB, fail_url,
         json.dumps(dict(sub, session_id="smoke-4")), "block", None),
        ("SubagentStop: verifier down -> pass (fail open)", SUB, down_url,
         json.dumps(dict(sub, session_id="smoke-5")), "pass", None),
    ]
    ok = 0
    with tempfile.TemporaryDirectory(prefix="vg-smoke-") as tmp:
        home = os.path.join(tmp, "home")
        os.mkdir(home)
        for name, gate, url, stdin_text, want, judge in cases:
            proc = run(gate, url, stdin_text, home, judge)
            try:
                out = json.loads(proc.stdout.strip())
                got = "block" if out.get("decision") == "block" else "pass"
            except ValueError:
                out, got = proc.stdout.strip(), "invalid-json"
            if proc.returncode == 0 and got == want:
                ok += 1
                print("  PASS  %s" % name)
            else:
                print("  FAIL  %s -> rc=%d got=%s stdout=%r stderr=%r"
                      % (name, proc.returncode, got, proc.stdout[:200], proc.stderr[-300:]))
        state = os.path.join(home, ".claude", "validation-gate")
        comp, subdir = os.path.join(state, "completion"), os.path.join(state, "subagent")
        files_ok = (os.path.isdir(comp) and stat.S_IMODE(os.stat(comp).st_mode) == 0o700
                    and any(n.endswith(".json") for n in os.listdir(comp))
                    and any(n.endswith(".json") for n in os.listdir(subdir)))
        if files_ok:
            ok += 1
            print("  PASS  verdict files written under a 0700 state dir")
        else:
            print("  FAIL  verdict files missing or the state dir is not 0700")
    total = len(cases) + 1
    print("smoke_hooks: %d/%d passed" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
