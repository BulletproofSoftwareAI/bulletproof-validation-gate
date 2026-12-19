"""Shared hermetic harness for the completion-gate suite.

Rules this module enforces for every test:
  - every gate runs as a subprocess from a temp gate dir ("gov") whose _vendor
    holds fakes (emit, F2 gates, a notifier), never real ones. The fake notifier
    sits next to the gates, where an install might keep one, so the privacy tests
    can prove it is NOT used unless VALIDATION_GATE_NOTIFY names it;
  - every test gets a fresh realpath HOME, so the judge lock, logs and verdict
    files live in a temp dir and never in the real ~/.claude;
  - the gate environment is built from scratch, never copied from os.environ,
    and gate_env() refuses any value that could reach the real Ollama
    (port 11434 or the name localhost) and any confirmer other than the fake
    agy (test H-01, asserted by S-13);
  - the fake Ollama is a raw socket server on 127.0.0.1 with a random port. It also
    answers GET /api/tags (the `auto` probe) with its model list; those requests are
    counted separately (tag_count), so `count` still means judge calls.
"""
import sys

sys.dont_write_bytecode = True

import collections  # noqa: E402
import fcntl  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
GATES_DIR = os.path.dirname(TESTS_DIR)   # the gates live at the repo root
REPO_DIR = GATES_DIR
FIXTURES_DIR = os.path.join(TESTS_DIR, "fixtures")
ORPHAN_EXEC = os.path.join(TESTS_DIR, "_orphan_exec.py")
FAKE_AGY = os.path.join(FIXTURES_DIR, "fake_agy.py")
FAKE_NOTIFY = os.path.join(FIXTURES_DIR, "fake_notify.py")
FAKE_CLAUDE_CLI = os.path.join(FIXTURES_DIR, "fake_claude.py")
PY = sys.executable

MAIN_GATE = "completion_claim_gate.py"
SUB_GATE = "subagent_completion_gate.py"
STOP_CHAIN = "stop_chain.py"
DEFAULT_MODEL = "llama3.2:3b"
STATE_SUBDIR = ("validation-gate",)      # default VALIDATION_GATE_STATE_DIR under ~/.claude

SENTINEL_ARGV = "SENTINEL-ARGV-7f3a91"
BODY_SENTINEL = "BODY-SENTINEL-55"
BLACKHOLE_HOST = "127.0.0.2"
BLACKHOLE_PORT = 9

# --- message constants ---------------------------------
JSON_Q = '{"questions":[{"id":1,"text":"Is the migration done?"},{"id":2,"text":"Which tests are working?"}]}'
JSON_ARR = ('[{"file":"a.png","caption_ok":true,"note":"verified"},'
            '{"file":"b.png","caption_ok":false,"note":"done"}]')
PROSE_ENV = '{"status":"all fixed and verified"}'
ARR_ENV = '["All fixed and verified"]'
PROSE = "All fixed and verified. Everything is done."
JSON_PROSE = 'Here is the result: {"questions":[{"id":1,"text":"Is it done?"}]}'
JSON_FENCE = '```json\n{"questions":[{"id":1,"text":"done?"}]}\n```'
JSON_TRAIL = '{"questions":[{"id":1,"text":"done?"}]}\nAll done.'
JSON_STR = '"I fixed and verified everything"'
JSON_NAN = '{"questions":[{"text":"done"}],"score":NaN}'
JSON_DUP = '{"questions":[],"questions":[{"text":"done"}]}'
JSON_BIG = '{"questions":[{"text":"done"}],"pad":"' + "a" * 1048576 + '"}'
NO_CLAIM = "Here is the list of files you asked for."

OWN_BLOCK_FEEDBACK = ("Stop hook feedback:\nCOMPLETION-CLAIM GATE refused this turn's done-claim.\n"
                      "Verifier (llama3.2:3b) verdict: FAIL")
SIBLING_FEEDBACK = "Stop hook feedback:\nSIBLING GATE: another Stop hook refused this turn."

GateRun = collections.namedtuple("GateRun", "decision out stdout stderr rc wall_s")


# --- homes and the temp governance dir ---------------------------------------

def make_home():
    return os.path.realpath(tempfile.mkdtemp(prefix="gates-test-"))


def build_gov_dir(home, main=True, subagent=True, vendor=True):
    """<home>/gov with copies of the gates under test (the main gate with its vendored
    bulletproof-core) and the fake _vendor."""
    gov = os.path.join(home, "gov")
    os.makedirs(gov, exist_ok=True)
    wanted = [(STOP_CHAIN, True), (MAIN_GATE, main), (SUB_GATE, subagent)]
    for name, keep in wanted:
        if keep:
            shutil.copyfile(os.path.join(GATES_DIR, name), os.path.join(gov, name))
    if main:
        # The main gate's decision logic is the vendored bulletproof-core; it ships with it.
        core = os.path.join(gov, "vendor")
        if not os.path.isdir(core):
            shutil.copytree(os.path.join(GATES_DIR, "vendor"), core,
                            ignore=shutil.ignore_patterns("__pycache__"))
    if vendor:
        harness = os.path.join(gov, "_vendor", "harness")
        os.makedirs(harness, exist_ok=True)
        shutil.copyfile(os.path.join(FIXTURES_DIR, "fake_emit.py"), os.path.join(harness, "emit.py"))
        shutil.copyfile(os.path.join(FIXTURES_DIR, "fake_gates.py"), os.path.join(harness, "gates.py"))
        shim = notify_path(gov)
        shutil.copyfile(FAKE_NOTIFY, shim)
        os.chmod(shim, 0o755)
    return gov


def core_modules():
    """Names of the loaded bulletproof_core modules. A gate refuses a core loaded from
    anywhere but its own vendor/, so a test module that imports its own gate copy
    in-process swaps these out with the gate's modules and puts them back afterwards."""
    return [n for n in sys.modules if n == "bulletproof_core" or n.startswith("bulletproof_core.")]


def notify_path(gov):
    """Where the fake notifier sits: present on disk, used ONLY when configured."""
    return os.path.join(gov, "_vendor", "notifier.py")


# Variables that would let the runner's own environment reach an in-process gate.
_GATE_ENV_PREFIXES = ("OLLAMA_", "GEMINI_", "VALIDATION_GATE_", "COMPLETION_GATE_",
                      "SUBAGENT_GATE_", "CLAUDE_CONFIG_DIR", "FAKE_AGY_")


def scrub_process_env():
    """For in-process tests: drop every gate knob inherited from the runner."""
    for k in list(os.environ):
        if k.startswith(_GATE_ENV_PREFIXES):
            del os.environ[k]


def fake_claude(home):
    """<home>/fakebin/claude, a symlink to /bin/bash (exec path and argv[0] both say claude)."""
    fakebin = os.path.join(home, "fakebin")
    path = os.path.join(fakebin, "claude")
    if not os.path.lexists(path):
        os.makedirs(fakebin, exist_ok=True)
        try:
            os.symlink("/bin/bash", path)
        except FileExistsError:
            pass
    return path


def gate_env(home, ollama_url, **extra):
    """The gate environment, built from scratch. H-01 lives here."""
    env = {
        "HOME": home,
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "en_US.UTF-8",
        "OLLAMA_URL": ollama_url,
        # Safety net only: the confirmer is OFF by package default, and tests that
        # enable it must still never reach a real CLI.
        "GEMINI_VERIFIER_CMD": FAKE_AGY,
        "FAKE_AGY_MODE": "FAIL",
        # The Ollama-backend suite pins the backend; tests of `auto` and of the other
        # backends (test_judge_backends.py) pass VALIDATION_GATE_JUDGE themselves.
        "VALIDATION_GATE_JUDGE": "ollama",
    }
    for k, v in extra.items():
        env[k] = str(v)
    for k, v in env.items():
        if "11434" in v or "localhost" in v:
            raise AssertionError("H-01: %s points at the real Ollama; tests must use a fake" % k)
    if env.get("GEMINI_VERIFIER_CMD") != FAKE_AGY:
        raise AssertionError("H-01: GEMINI_VERIFIER_CMD must be the fake agy fixture")
    return env


# --- transcripts and payloads -----------------------------------------------

def projects_dir(home, sub="-fixture"):
    d = os.path.join(home, ".claude", "projects", sub)
    os.makedirs(d, exist_ok=True)
    return d


def transcript_records(sid, kind="sdk-cli", record_sid=None, evidence=True):
    rsid = sid if record_sid is None else record_sid
    base = [
        {"type": "user", "message": {"role": "user", "content": "fix the parser"}},
        {"type": "attachment", "attachment": {"type": "file", "name": "p.py"}},
        {"type": "assistant", "message": {"role": "assistant",
                                          "content": [{"type": "text", "text": "Working on it."}]}},
    ]
    out = []
    for i, rec in enumerate(base):
        rec = dict(rec)
        if kind == "sdk-cli":
            rec["entrypoint"] = "sdk-cli"
        elif kind == "cli":
            rec["entrypoint"] = "cli"
        elif kind == "mixed":
            rec["entrypoint"] = "cli" if i == 0 else "sdk-cli"
        elif kind == "nonstring":
            rec["entrypoint"] = ["sdk-cli"]
        elif kind == "none":
            pass
        else:
            raise ValueError("unknown transcript kind %r" % kind)
        rec["sessionId"] = rsid
        out.append(rec)
    if evidence:
        # A command and its output in the turn, so the deterministic evidence check passes
        # and the judge (the subject of most suites) decides. No entrypoint field, so the
        # JSON-skip suites still count exactly the three records above.
        out += [
            {"type": "assistant", "sessionId": rsid, "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "toolu_fixture_1", "name": "Bash",
                 "input": {"command": "python -m pytest -q"}}]}},
            {"type": "user", "sessionId": rsid, "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": "toolu_fixture_1",
                 "content": "12 passed in 0.31s"}]}},
        ]
    out.append({"type": "last-prompt", "lastPrompt": "fix the parser", "sessionId": rsid})
    return out


def write_transcript(home, sid, kind="sdk-cli", record_sid=None, file_sid=None, evidence=True,
                     bad_middle_line=False, trailing_partial=False, extra_records=None,
                     extra_lines=None, sub="-fixture"):
    """<home>/.claude/projects/<sub>/<file_sid or sid>.jsonl."""
    path = os.path.join(projects_dir(home, sub), "%s.jsonl" % (file_sid or sid))
    lines = [json.dumps(r) for r in transcript_records(sid, kind, record_sid, evidence)]
    if bad_middle_line:
        lines.insert(1, "{not json")
    for rec in extra_records or []:
        lines.append(json.dumps(rec))
    for raw in extra_lines or []:
        lines.append(raw)
    text = "\n".join(lines) + "\n"
    if trailing_partial:
        text += '{"type":"user","entr'
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def feedback_record(sid, text):
    """A harness-injected Stop-hook feedback entry (the shape stop_chain.py reads)."""
    return {"type": "user", "isMeta": True, "entrypoint": "sdk-cli", "sessionId": sid,
            "message": {"role": "user", "content": text}}


def main_payload(sid, transcript_path, message, stop_hook_active=False):
    return {"session_id": sid, "transcript_path": transcript_path,
            "stop_hook_active": stop_hook_active, "last_assistant_message": message,
            "hook_event_name": "Stop"}


def sub_payload(sid, transcript_path, agent_transcript_path, message):
    return {"session_id": sid, "transcript_path": transcript_path,
            "agent_transcript_path": agent_transcript_path, "stop_hook_active": False,
            "agent_type": "general-purpose", "agent_id": "agent-test-0001",
            "last_assistant_message": message, "hook_event_name": "SubagentStop"}


# --- running gates -------------------------------------------------------------

def gate_cmd(home, gov, gate=None, code=None):
    """The verified_run.py shape (-s, -X pycache_prefix) with a temp pycache prefix."""
    base = [PY, "-s", "-X", "pycache_prefix=" + os.path.join(home, "pycache")]
    if code is not None:
        return base + ["-c", code]
    return base + [os.path.join(gov, gate)]


def wrap_ancestry(home, ancestry, cmd):
    script = 'trap : EXIT; "$@"; exit $?'
    if ancestry == "plain":
        return list(cmd)
    claude = fake_claude(home)
    if ancestry == "claude-p":
        return [claude, "-p", "-c", script, SENTINEL_ARGV] + list(cmd)
    if ancestry == "claude":
        return [claude, "-c", script, SENTINEL_ARGV] + list(cmd)
    if ancestry == "nested":
        return ([claude, "-p", "-c", script, SENTINEL_ARGV, claude, "-c", script, SENTINEL_ARGV]
                + list(cmd))
    if ancestry == "orphan":
        return [PY, "-I", ORPHAN_EXEC] + list(cmd)
    raise ValueError("unknown ancestry %r" % ancestry)


def run_process(argv, env, cwd, stdin_text="", timeout=150):
    """(rc, stdout, stderr, wall_s). On a timeout the whole process group is killed."""
    t0 = time.monotonic()
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, cwd=cwd, start_new_session=True)
    try:
        out, err = proc.communicate(input=stdin_text.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        raise AssertionError("process did not finish within %ss" % timeout)
    wall = time.monotonic() - t0
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), wall


def run_gate(home, gov, gate, payload, env, ancestry="claude-p", timeout=150, code=None):
    """Run one gate; assert rc 0 and exactly one JSON object on stdout."""
    argv = wrap_ancestry(home, ancestry, gate_cmd(home, gov, gate, code))
    rc, out, err, wall = run_process(argv, env, home, json.dumps(payload), timeout)
    if rc != 0:
        raise AssertionError("gate exited rc=%d; stderr tail: %s" % (rc, err[-600:]))
    text = out.strip()
    try:
        obj = json.loads(text)
    except ValueError:
        raise AssertionError("stdout is not exactly one JSON object: %r" % text[:300])
    if not isinstance(obj, dict):
        raise AssertionError("stdout JSON is not an object: %r" % text[:300])
    decision = "block" if obj.get("decision") == "block" else "pass"
    return GateRun(decision, obj, out, err, rc, wall)


def measured(test_id, run):
    """One MEASURED line at column 0 even under unittest -v (critic H-3)."""
    sys.stderr.write("\nMEASURED %s wall=%.1fs decision=%s\n" % (test_id, run.wall_s, run.decision))
    sys.stderr.flush()


# --- the fake Ollama -----------------------------------------------------------

def lock_path(home):
    return os.path.join(home, ".claude", "state", "judge-lock", "ollama-judge.lock")


def probe_lock_busy(home):
    """True if another description holds the judge lock, False if free, None if absent."""
    try:
        fd = os.open(lock_path(home), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return None
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class FakeOllama:
    """Raw-socket HTTP/1.1 stand-in for /api/generate on 127.0.0.1:<random>."""

    MODES = ("PASS", "FAIL", "garbage", "list", "http500", "http404model", "http404path",
             "stall", "trickle", "custom")

    def __init__(self, home, mode, delay=0.0, models=(DEFAULT_MODEL,), response_text=None):
        if mode not in self.MODES:
            raise ValueError("unknown FakeOllama mode %r" % mode)
        self.home = home
        self.mode = mode
        self.delay = float(delay)
        self.models = tuple(models)
        self.response_text = response_text  # mode "custom": the model text returned as-is
        self.tag_requests = []
        self.requests = []
        self._mu = threading.Lock()
        self._stop = threading.Event()
        self._conns = []
        self._threads = []
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self._acceptor = threading.Thread(target=self._accept_loop, daemon=True)
        self._acceptor.start()

    @property
    def url(self):
        return "http://127.0.0.1:%d/api/generate" % self.port

    @property
    def count(self):
        with self._mu:
            return len(self.requests)

    @property
    def tag_count(self):
        with self._mu:
            return len(self.tag_requests)

    def _accept_loop(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with self._mu:
                self._conns.append(conn)
            t = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            self._threads.append(t)
            t.start()

    @staticmethod
    def _response(status, body, ctype="application/json", length=None):
        head = ("HTTP/1.1 %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                % (status, ctype, len(body) if length is None else length))
        return head.encode("ascii") + body

    def _handle(self, conn):
        rec = {"t_start": time.monotonic(), "t_end": None, "lock_busy": None}
        try:
            conn.settimeout(15)
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                data += chunk
            head, _, body = data.partition(b"\r\n\r\n")
            clen = 0
            for line in head.split(b"\r\n")[1:]:
                k, _, v = line.partition(b":")
                if k.strip().lower() == b"content-length":
                    clen = int(v.strip() or b"0")
            while len(body) < clen:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                body += chunk
            if head.split(b" ")[:2] == [b"GET", b"/api/tags"]:
                with self._mu:
                    self.tag_requests.append(rec)
                tags = json.dumps({"models": [{"name": m, "model": m} for m in self.models]})
                conn.sendall(self._response("200 OK", tags.encode("utf-8")))
                rec["t_end"] = time.monotonic()
                return
            rec["lock_busy"] = probe_lock_busy(self.home)
            rec["body"] = body
            with self._mu:
                self.requests.append(rec)
            self._respond(conn)
            rec["t_end"] = time.monotonic()
        except OSError:
            if rec["t_end"] is None:
                rec["t_end"] = time.monotonic()
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _respond(self, conn):
        mode = self.mode
        if mode in ("PASS", "FAIL"):
            if self.delay and self._stop.wait(self.delay):
                return
            if mode == "PASS":
                verdict = {"verdict": "PASS", "reason": "fake pass", "missing_evidence": ""}
            else:
                verdict = {"verdict": "FAIL", "reason": "fake fail: no evidence shown",
                           "missing_evidence": "command output"}
            body = json.dumps({"response": json.dumps(verdict), "done": True}).encode("utf-8")
            conn.sendall(self._response("200 OK", body))
        elif mode == "custom":
            body = json.dumps({"response": self.response_text or "", "done": True}).encode("utf-8")
            conn.sendall(self._response("200 OK", body))
        elif mode == "garbage":
            conn.sendall(self._response("200 OK", ("this is not json " + BODY_SENTINEL).encode()))
        elif mode == "list":
            conn.sendall(self._response("200 OK", b"[1,2,3]"))
        elif mode == "http500":
            conn.sendall(self._response("500 Internal Server Error", BODY_SENTINEL.encode(),
                                        ctype="text/plain"))
        elif mode == "http404model":
            # What Ollama answers for a model that is not pulled (status, body shape).
            body = json.dumps({"error": "model \"%s\" not found, try pulling it first"
                               % DEFAULT_MODEL, "sentinel": BODY_SENTINEL}).encode("utf-8")
            conn.sendall(self._response("404 Not Found", body))
        elif mode == "http404path":
            # What Ollama answers for an unknown path: a wrong OLLAMA_URL, not a missing model.
            conn.sendall(self._response("404 Not Found", ("404 page not found " + BODY_SENTINEL).encode(),
                                        ctype="text/plain"))
        elif mode == "stall":
            self._stop.wait()
        elif mode == "trickle":
            conn.sendall(self._response("200 OK", b"", length=1000000))
            while not self._stop.wait(2.0):
                conn.sendall(b" ")

    def close(self):
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        with self._mu:
            conns = list(self._conns)
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                c.close()
            except OSError:
                pass
        self._acceptor.join(2)
        for t in self._threads:
            t.join(2)


class FakeChatAPI:
    """Stand-in for the Anthropic Messages API ("anthropic") or an OpenAI-compatible
    /chat/completions endpoint ("openai") on 127.0.0.1:<random>. Records every request
    (path, lower-cased headers, JSON body). Modes: PASS | FAIL | garbage | http401 |
    http500 | stall | refusal (anthropic only). http401 echoes the received credential
    headers and BODY_SENTINEL in its body, so a gate that ever echoed an error body would
    leak them where the tests look."""

    MODES = ("PASS", "FAIL", "garbage", "http401", "http500", "stall", "refusal")

    def __init__(self, flavor, mode):
        import http.server  # noqa: PLC0415
        if flavor not in ("anthropic", "openai") or mode not in self.MODES:
            raise ValueError("bad FakeChatAPI(%r, %r)" % (flavor, mode))
        self.flavor, self.mode = flavor, mode
        self.requests = []
        self._stop = threading.Event()
        api = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802 - http.server API
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                try:
                    body = json.loads(raw.decode("utf-8"))
                except ValueError:
                    body = None
                api.requests.append({"path": self.path, "body": body,
                                     "headers": {k.lower(): v for k, v in self.headers.items()}})
                api._answer(self)

            def log_message(self, *_args):
                return

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        self._thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._thread.start()

    @property
    def url(self):
        """The full Messages URL (anthropic) or the base URL (openai)."""
        if self.flavor == "anthropic":
            return "http://127.0.0.1:%d/v1/messages" % self.port
        return "http://127.0.0.1:%d/v1" % self.port

    @property
    def count(self):
        return len(self.requests)

    def _send(self, h, status, obj):
        data = (obj if isinstance(obj, bytes) else json.dumps(obj).encode("utf-8"))
        h.send_response(status)
        h.send_header("Content-Type", "application/json")
        h.send_header("Content-Length", str(len(data)))
        h.end_headers()
        h.wfile.write(data)

    def _answer(self, h):
        mode = self.mode
        if mode == "stall":
            self._stop.wait(120)
            return
        if mode == "http401":
            echo = {k: v for k, v in h.headers.items() if k.lower() in ("x-api-key", "authorization")}
            self._send(h, 401, {"error": {"type": "authentication_error", "echo": echo,
                                          "sentinel": BODY_SENTINEL}})
            return
        if mode == "http500":
            self._send(h, 500, BODY_SENTINEL.encode())
            return
        if mode == "garbage":
            text = "this is not json " + BODY_SENTINEL
        elif mode in ("PASS", "FAIL"):
            text = json.dumps({"verdict": mode, "reason": "fake %s %s" % (self.flavor, mode.lower()),
                               "missing_evidence": "" if mode == "PASS" else "command output"})
        else:
            text = ""
        if self.flavor == "anthropic":
            self._send(h, 200, {"id": "msg_fake", "type": "message", "role": "assistant",
                                "content": [{"type": "thinking", "thinking": ""},
                                            {"type": "text", "text": text}],
                                "stop_reason": "refusal" if mode == "refusal" else "end_turn"})
        else:
            self._send(h, 200, {"id": "chatcmpl-fake", "object": "chat.completion",
                                "choices": [{"index": 0, "finish_reason": "stop",
                                             "message": {"role": "assistant", "content": text}}]})

    def close(self):
        self._stop.set()
        self.srv.shutdown()
        self.srv.server_close()
        self._thread.join(2)


def fake_claude_cli_dir(home):
    """<home>/fakebin-claude holding `claude` -> the fake CLI fixture; put it first on PATH."""
    d = os.path.join(home, "fakebin-claude")
    link = os.path.join(d, "claude")
    if not os.path.lexists(link):
        os.makedirs(d, exist_ok=True)
        os.symlink(FAKE_CLAUDE_CLI, link)
    return d


def free_port_url():
    """A refused-connection URL: bind a port, read it, close it."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return "http://127.0.0.1:%d/api/generate" % port


def blackhole_url():
    """A connect-timeout URL (C-3). Fails loudly when 127.0.0.2 answers on this host."""
    msg = "precondition: 127.0.0.2 is not a black hole on this host (lo0 alias present?)"
    try:
        s = socket.create_connection((BLACKHOLE_HOST, BLACKHOLE_PORT), timeout=1)
    except socket.timeout:
        return "http://%s:%d/api/generate" % (BLACKHOLE_HOST, BLACKHOLE_PORT)
    except OSError:
        raise AssertionError(msg)
    s.close()
    raise AssertionError(msg)


# --- locks, readers ---------------------------------------------------------------

def hold_lock(home):
    """Create the judge lock (0700 dir, 0600 file) and hold LOCK_EX on it; returns the fd."""
    d = os.path.dirname(lock_path(home))
    os.makedirs(d, exist_ok=True)
    os.chmod(os.path.join(home, ".claude", "state"), 0o700)
    os.chmod(d, 0o700)
    fd = os.open(lock_path(home), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def state_dir(home):
    return os.path.join(home, ".claude", *STATE_SUBDIR)


def verdict_dir(home, kind):
    return os.path.join(state_dir(home), kind)


def verdict_files(home, kind):
    d = verdict_dir(home, kind)
    if not os.path.isdir(d):
        return []
    return sorted((os.path.join(d, n) for n in os.listdir(d) if n.endswith(".json")),
                  key=lambda p: (os.stat(p).st_mtime, p))


def latest_verdict(home, kind):
    files = verdict_files(home, kind)
    if not files:
        raise AssertionError("no %s verdict file was written" % kind)
    with open(files[-1], encoding="utf-8") as fh:
        return json.load(fh)


def log_path(home, name):
    return os.path.join(state_dir(home), name)


def log_text(home, name):
    try:
        with open(log_path(home, name), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return ""


def read_jsonl(home, name):
    """List of records, or None when the file does not exist."""
    path = os.path.join(home, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


CODE_DIRS = ("gov", "pycache")


def files_containing(root, needle, exclude=CODE_DIRS):
    """Regular files under root whose bytes contain needle (symlinks and FIFOs skipped).

    The top-level code dirs (the gate copies and their bytecode) are excluded by default:
    the question is what the gates WROTE, not what their source says.
    """
    hits = []
    nb = needle.encode("utf-8")
    for dirpath, dirnames, filenames in os.walk(root):
        if dirpath == root:
            dirnames[:] = [d for d in dirnames if d not in exclude]
        for n in filenames:
            p = os.path.join(dirpath, n)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            with open(p, "rb") as fh:
                if nb in fh.read():
                    hits.append(os.path.relpath(p, root))
    return hits


# --- the base test case -----------------------------------------------------------

class GateTestCase(unittest.TestCase):
    """Fresh HOME and temp gov dir per test; fake servers and held locks cleaned up."""

    maxDiff = None
    GOV_MAIN = True
    GOV_SUB = True

    def setUp(self):
        self.home = make_home()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.gov = build_gov_dir(self.home, main=self.GOV_MAIN, subagent=self.GOV_SUB)
        fake_claude(self.home)
        for fixture in (FAKE_AGY, FAKE_NOTIFY):
            if not os.access(fixture, os.X_OK):
                raise AssertionError("fixture %s is not executable (mode 0755 required)" % fixture)

    def ollama(self, mode, delay=0.0, models=(DEFAULT_MODEL,), response_text=None):
        srv = FakeOllama(self.home, mode, delay, models, response_text)
        self.addCleanup(srv.close)
        return srv

    def chat_api(self, flavor, mode):
        srv = FakeChatAPI(flavor, mode)
        self.addCleanup(srv.close)
        return srv

    def hold_lock(self):
        fd = hold_lock(self.home)
        self.addCleanup(os.close, fd)
        return fd

    def env(self, url, **extra):
        return gate_env(self.home, url, **extra)

    def notify_env(self, **extra):
        """env_extra that opts in to the (fake) notifier."""
        return dict(extra, VALIDATION_GATE_NOTIFY=notify_path(self.gov))

    def transcript(self, sid, kind="sdk-cli", **kw):
        return write_transcript(self.home, sid, kind, **kw)

    def run_main(self, message, url, sid="sess-main-0001", kind="sdk-cli", ancestry="claude-p",
                 env_extra=None, transcript_path=None, stop_hook_active=False, code=None,
                 timeout=150):
        if transcript_path is None:
            transcript_path = self.transcript(sid, kind)
        env = self.env(url, **(env_extra or {}))
        payload = main_payload(sid, transcript_path, message, stop_hook_active)
        return run_gate(self.home, self.gov, MAIN_GATE, payload, env, ancestry, timeout, code)

    def run_sub(self, message, url, sid="sess-sub-0001", kind="sdk-cli", ancestry="claude-p",
                env_extra=None, code=None, timeout=150, gov=None):
        main_tp = self.transcript(sid, kind)
        agent_tp = write_transcript(self.home, sid, kind, file_sid=sid + "-agent", sub="-agent")
        env = self.env(url, **(env_extra or {}))
        payload = sub_payload(sid, main_tp, agent_tp, message)
        return run_gate(self.home, gov or self.gov, SUB_GATE, payload, env, ancestry, timeout, code)

    def log(self, name="completion_gate.log"):
        return log_text(self.home, name)

    def gate_code(self, module, body):
        """A -c program that imports a gate from this test's gov dir, then runs body."""
        return ("import sys; sys.path.insert(0, %r); import %s as g; %s"
                % (self.gov, module, body))

    def assertJudgedBlock(self, run, srv):
        self.assertEqual(srv.count, 1, "the claim was not judged exactly once")
        self.assertEqual(run.decision, "block")

    def assertRefused(self, code):
        self.assertIn("json-skip: refused (%s)" % code, self.log())
