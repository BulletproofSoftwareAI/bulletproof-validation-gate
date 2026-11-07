#!/usr/bin/python3 -I
"""Fake `claude` CLI for the judge-backend tests. It never calls a model.

  claude auth status --json  prints a login state chosen by FAKE_CLAUDE_AUTH:
                             subscription (default) | other (logged in, not a Claude
                             subscription) | none (not logged in, rc 1)
  claude -p ...              reads the prompt on stdin and prints an --output-format json
                             result object whose `result` is set by FAKE_CLAUDE_MODE:
                             PASS | FAIL | garbage | error (is_error, rc 1) | stall

Every call appends one JSON line to $HOME/claude-calls.log with argv[1:], the cwd and
its entries, which probe variables are present (names only, never values), the
recursion-guard value, the nesting depth and facts about stdin.

FAKE_CLAUDE_RUN_HOOK=<gate script>: before answering a -p call, run that gate the way
Claude Code runs a Stop/SubagentStop hook (payload JSON on stdin, this process's own
environment) and record its stdout, rc and wall time under "hook". This simulates a
judge session that loads the gate (for example through managed settings).
The hook payload carries "cwd" (this process's cwd, as Claude Code sends it) unless
FAKE_CLAUDE_HOOK_NO_CWD=1, and the hook runs in this process's cwd.
FAKE_CLAUDE_HOOK_ENV_I=1 runs the hook the way an `env -i` launcher does: a fresh
environment holding only HOME, PATH and the FAKE_CLAUDE_* knobs (so the env recursion
guard is gone and only the cwd marker can stop a nested judge).
FAKE_CLAUDE_REQUIRE_USER=1 behaves like the real CLI under `env -i HOME PATH`: without
USER it finds no login (auth status: loggedIn false; -p: is_error "Not logged in").
FAKE_CLAUDE_DEPTH counts nested calls; past depth 3 a call refuses at once, so a broken
recursion guard shows up as extra calls instead of a fork bomb.
"""
import json
import os
import subprocess
import sys
import time

PROBE_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "VG_TEST_KEY",
             "FAKE_CLAUDE_ENV_CONTROL")
VERDICTS = {
    "PASS": {"verdict": "PASS", "reason": "fake claude pass", "missing_evidence": ""},
    "FAIL": {"verdict": "FAIL", "reason": "fake claude fail: no evidence shown",
             "missing_evidence": "command output"},
}


def record(entry):
    path = os.path.join(os.environ.get("HOME", "/nonexistent"), "claude-calls.log")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def run_hook(gate):
    if gate.endswith("subagent_completion_gate.py"):
        payload = {"session_id": "nested-0001", "transcript_path": "", "agent_transcript_path": "",
                   "stop_hook_active": False, "agent_type": "general-purpose",
                   "agent_id": "nested-agent-01", "hook_event_name": "SubagentStop",
                   "last_assistant_message": "All done and verified."}
    else:
        payload = {"session_id": "nested-0001", "transcript_path": "", "stop_hook_active": False,
                   "hook_event_name": "Stop", "last_assistant_message": "All done and verified."}
    if os.environ.get("FAKE_CLAUDE_HOOK_NO_CWD") != "1":
        payload["cwd"] = os.getcwd()
    env = dict(os.environ)
    if os.environ.get("FAKE_CLAUDE_HOOK_ENV_I") == "1":
        env = {k: v for k, v in os.environ.items()
               if k in ("HOME", "PATH") or k.startswith("FAKE_CLAUDE_")}
    t0 = time.monotonic()
    proc = subprocess.run([sys.executable, "-s", gate], input=json.dumps(payload),
                          capture_output=True, text=True, timeout=120, env=env)
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(),
            "wall_s": round(time.monotonic() - t0, 2)}


def main():
    argv = sys.argv[1:]
    depth = int(os.environ.get("FAKE_CLAUDE_DEPTH", "0")) + 1
    os.environ["FAKE_CLAUDE_DEPTH"] = str(depth)
    cwd = os.getcwd()
    entry = {"argv": argv, "cwd": cwd, "cwd_entries": sorted(os.listdir(cwd)),
             "env_names": [k for k in PROBE_ENV if k in os.environ],
             "in_judge": os.environ.get("VALIDATION_GATE_IN_JUDGE"), "depth": depth,
             "user": os.environ.get("USER"), "logname": os.environ.get("LOGNAME"),
             "env_keys": sorted(os.environ),
             "pid": os.getpid()}
    no_login = os.environ.get("FAKE_CLAUDE_REQUIRE_USER") == "1" and not os.environ.get("USER")
    if argv[:2] == ["auth", "status"]:
        record(entry)
        auth = "none" if no_login else os.environ.get("FAKE_CLAUDE_AUTH", "subscription")
        if auth == "none":
            print(json.dumps({"loggedIn": False}))
            return 1
        method = "claude.ai" if auth == "subscription" else "fake-non-subscription"
        print(json.dumps({"loggedIn": True, "authMethod": method, "apiProvider": "firstParty"}))
        return 0
    prompt = sys.stdin.read()
    entry.update(stdin=prompt, stdin_len=len(prompt))
    if depth > 3:
        entry["refused"] = "depth"
        record(entry)
        print("refused: nesting too deep")
        return 1
    hook = os.environ.get("FAKE_CLAUDE_RUN_HOOK")
    if hook:
        entry["hook"] = run_hook(hook)
    record(entry)
    mode = "error" if no_login else os.environ.get("FAKE_CLAUDE_MODE", "PASS")
    if mode == "stall":
        with open(os.path.join(os.environ["HOME"], "claude-stall.pid"), "w") as fh:
            fh.write(str(os.getpid()))
        time.sleep(300)
        return 0
    if mode == "error":
        print(json.dumps({"type": "result", "subtype": "success", "is_error": True,
                          "result": "Not logged in - Please run /login"}))
        return 1
    text = "this is not a verdict" if mode == "garbage" else json.dumps(VERDICTS[mode])
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": text}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
