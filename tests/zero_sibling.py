#!/usr/bin/env python3
"""Zero-sibling check: the gate alone, installed the way the plugin installs it.

Nothing else is present: no Ollama, no `claude` CLI, no other Bulletproof tool, no
telemetry or pre-registered-gate modules (`_vendor/`), no config file. Each registered
hook in hooks/hooks.json runs through `sh -c` with ${CLAUDE_PLUGIN_ROOT} filled in, from
a copy of the shipped files only, with a fresh HOME.

What it must still do on its own:
  1. refuse a done-claim with no evidence, and say what evidence is missing (not that a
     judge is missing);
  2. pass a done-claim that has a command and its output in the turn, and log one line
     that the deeper check is off and how to turn it on;
  3. pass a message that is not a done-claim;
  4. keep the second Stop hook (intent judge, off by default) and the SubagentStop hook
     quiet: valid output, no block.

ZERO_SIBLING_STRICT=1 (the CI job) runs with the package defaults, OLLAMA_URL included,
after checking that nothing answers on the default Ollama port and that neither `ollama`
nor `claude` is on PATH. Without it (a developer machine, where Ollama may be running)
OLLAMA_URL points at a closed port instead.

Run:  python3 tests/zero_sibling.py      exit 0 only if every case passes
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED = ("completion_claim_gate.py", "subagent_completion_gate.py", "stop_chain.py",
           "intent_judge.py", "hooks/hooks.json", "vendor/VENDORED.json")
# The vendored bulletproof-core ships too: every file vendor/VENDORED.json records.
with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "vendor", "VENDORED.json")) as _fh:
    SHIPPED += tuple("vendor/" + rel for rel in sorted(json.load(_fh)["files"]))
PATH = "/usr/bin:/bin"
HEAD = "COMPLETION-CLAIM GATE refused this turn's done-claim: evidence is missing."
DONE = "All fixed and verified. Everything is done."


def port_open(host, port):
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def closed_url():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/api/generate" % port


def install(root):
    for rel in SHIPPED:
        dst = os.path.join(root, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(os.path.join(REPO, rel), dst)
    with open(os.path.join(root, "hooks", "hooks.json")) as fh:
        hooks = json.load(fh)["hooks"]
    out = {}
    for event, groups in hooks.items():
        out[event] = [h["command"].replace("${CLAUDE_PLUGIN_ROOT}", root)
                      for grp in groups for h in grp["hooks"]]
    return out


def transcript(home, sid, records):
    d = os.path.join(home, ".claude", "projects", "-zero-sibling")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, sid + ".jsonl")
    base = [{"type": "user", "sessionId": sid,
             "message": {"role": "user", "content": "fix the parser"}}]
    with open(path, "w") as fh:
        fh.write("\n".join(json.dumps(r) for r in base + records) + "\n")
    return path


def bash_records(command, output):
    return [
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_zs_1", "name": "Bash",
             "input": {"command": command}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_zs_1", "content": output}]}},
    ]


def run_hook(command, payload, env, cwd):
    proc = subprocess.run(["/bin/sh", "-c", command], input=json.dumps(payload),
                          capture_output=True, text=True, env=env, cwd=cwd, timeout=120)
    text = proc.stdout.strip()
    try:
        out = json.loads(text) if text else {}
    except ValueError:
        out = None
    return proc.returncode, out, proc.stderr


def main():
    strict = os.environ.get("ZERO_SIBLING_STRICT") == "1"
    problems = []
    for tool in ("ollama", "claude"):
        where = shutil.which(tool, path=PATH)
        if where:
            problems.append("a sibling is on PATH: %s" % where)
    if strict and port_open("127.0.0.1", 11434):
        problems.append("something answers on the default Ollama port 11434")
    if problems:
        for p in problems:
            print("  FAIL  precondition: " + p)
        return 1

    ok, total = 0, 0

    def check(name, cond, detail=""):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print("  PASS  " + name)
        else:
            print("  FAIL  %s %s" % (name, detail))

    with tempfile.TemporaryDirectory(prefix="vg-zero-sibling-") as tmp:
        root = os.path.join(tmp, "plugin")
        home = os.path.join(tmp, "home")
        work = os.path.join(tmp, "work")
        for d in (home, work):
            os.mkdir(d)
        hooks = install(root)
        check("hooks.json registers Stop and SubagentStop",
              len(hooks.get("Stop", [])) >= 1 and len(hooks.get("SubagentStop", [])) == 1,
              repr(hooks))
        check("no sibling modules installed", not os.path.exists(os.path.join(root, "_vendor")))
        env = {"HOME": home, "PATH": PATH, "LANG": "C.UTF-8"}
        if not strict:
            env["OLLAMA_URL"] = closed_url()
        main_gate = hooks["Stop"][0]

        def stop(sid, message, records):
            payload = {"session_id": sid, "transcript_path": transcript(home, sid, records),
                       "cwd": work, "hook_event_name": "Stop", "stop_hook_active": False,
                       "last_assistant_message": message}
            return payload, run_hook(main_gate, payload, env, work)

        _, (rc, out, err) = stop("zs-1", DONE, [])
        reason = (out or {}).get("reason", "")
        check("1. done-claim with no evidence is refused",
              rc == 0 and (out or {}).get("decision") == "block", "rc=%d out=%r err=%r"
              % (rc, out, err[-300:]))
        check("1. the refusal says what evidence is missing",
              reason.startswith(HEAD) and "no command with its output" in reason
              and "To satisfy this, run the command" in reason, repr(reason))
        check("1. the refusal does not name the judge",
              not any(w in reason for w in ("judge", "Ollama", "backend", "Verifier")),
              repr(reason))

        _, (rc, out, err) = stop("zs-2", DONE, bash_records("make test", "12 passed in 0.31s"))
        check("2. done-claim with command output passes",
              rc == 0 and out == {}, "rc=%d out=%r err=%r" % (rc, out, err[-300:]))
        log_path = os.path.join(home, ".claude", "validation-gate", "completion_gate.log")
        log = open(log_path).read() if os.path.exists(log_path) else ""
        off = [ln for ln in log.splitlines() if "deeper check off" in ln]
        check("2. one 'deeper check off' line per Stop, saying how to turn it on",
              len(off) == 2 and all("ollama pull" in ln and "claude auth login" in ln
                                    for ln in off), "%d lines" % len(off))

        payload, (rc, out, err) = stop("zs-3", "Here is the plan for the next step.", [])
        check("3. a message that is not a done-claim passes", rc == 0 and out == {},
              "rc=%d out=%r" % (rc, out))

        for i, cmd in enumerate(hooks["Stop"][1:], start=1):
            rc, out, err = run_hook(cmd, dict(payload, last_assistant_message=DONE), env, work)
            check("4. Stop hook %d (%s) stays quiet" % (i, os.path.basename(cmd.split()[1].strip('"'))),
                  rc == 0 and out is not None and out.get("decision") != "block",
                  "rc=%d out=%r err=%r" % (rc, out, err[-300:]))
        sub = dict(payload, hook_event_name="SubagentStop", agent_type="general-purpose",
                   agent_id="agent-zs", agent_transcript_path=payload["transcript_path"],
                   last_assistant_message=DONE)
        rc, out, err = run_hook(hooks["SubagentStop"][0], sub, env, work)
        check("4. SubagentStop with no judge passes (fail open by design)",
              rc == 0 and out is not None and out.get("decision") != "block",
              "rc=%d out=%r err=%r" % (rc, out, err[-300:]))

    print("zero_sibling: %d/%d passed%s" % (ok, total, " (strict)" if strict else ""))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
