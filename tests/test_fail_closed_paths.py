"""X-*: fail-closed paths found by the 2026-11-04 claim audit, end to end through real
sockets against a stub Ollama on a free 127.0.0.1 port.

  X-01  a continuation of the gate's own verifier-ERROR block ("could not verify") is
        let through without a second judge call: one block per turn chain
  X-02  a sibling's block does not spend the ERROR budget: the claim is judged again
  X-03  a well-formed JSON reply whose verdict is neither PASS nor FAIL (or missing) is a
        verifier ERROR: the main gate blocks; the subagent gate follows its own
        fail-open default and blocks with SUBAGENT_GATE_FAIL_CLOSED=1
  X-04  lower-case and padded PASS / FAIL still parse as PASS / FAIL
  X-05  a float or non-integer timeout setting (environment or config file) never
        crashes a gate: a decision is printed and rc is 0
  X-06  an Ollama HTTP 500 is reported as "returned HTTP 500", not "unreachable"
  X-07  the block message names the config file in use, not always the per-user path
  X-08  a user:password@ part of OLLAMA_URL never reaches a block message, stderr, the
        log or a verdict file (both gates)
  X-09  OLLAMA_URL forms urllib cannot open or that hide credentials (no port, a bad
        port, an IPv6 literal, a percent-encoded password, no scheme): both gates, judge
        auto and ollama, print their documented decision with rc 0, and the password is in
        no stdout, stderr, log, verdict file or notifier body
  X-10  the subagent gate ALONE (main gate not importable, fallback helpers): the same
        URLs leak nothing, and the fallback parser refuses a verdict other than PASS/FAIL
  X-11  an unexpected exception while resolving the judge is an ERROR verdict (main gate
        blocks, subagent gate follows SUBAGENT_GATE_FAIL_CLOSED), never a traceback
  X-12  a timeout of 1e10 s or more is clamped to the documented maximum (3600 s): the
        claim is judged, not failed open on an OverflowError
  X-13  an OLLAMA_URL urllib cannot even build a request from (a malformed IPv6 literal,
        an unclosed bracket, an empty host, a port over 65535, spaces and control
        characters, NUL from the config file): both gates, judge auto and ollama, print
        their documented ERROR decision with rc 0 and no traceback. (X-09/X-13 under auto:
        a URL WITHOUT userinfo leaves no judge at all, so the main gate's documented decision
        is deterministic-only, a pass on the harness transcript's evidence; see judge_off)
  X-14  ambiguous userinfo (no scheme and '://' inside the password, '@' and ':' in the
        password, several '@'): the password is in no stdout, stderr, log, verdict file
        or notifier body, with either gate and either judge. Also compatibility
        delimiters urllib NFKC-normalizes ('＠' U+FF20, '﹫' U+FE6B, '：' U+FF1A, '／'
        U+FF0F) in OLLAMA_URL (judges auto and ollama), VALIDATION_GATE_ANTHROPIC_URL and
        VALIDATION_GATE_OPENAI_BASE_URL, fail closed and fail open, and the sub gate alone
  X-15  a judge URL that carries a user:password@ part (also behind a percent-encoded
        '@': %40, %EF%BC%A0, %EF%B9%AB) is refused before any request is built or sent:
        with http_proxy / https_proxy pointing at a local recording listener, nothing at
        all reaches it (no request line, no CONNECT), with either gate, every judge, fail
        closed and fail open, and the sub gate alone; the verdict is ERROR and the password
        is in no stdout, stderr, log, verdict file or notifier body. Control: a URL
        without userinfo does reach the listener, so the proxy variables are in effect
  X-16  a redirect is never followed: a judge origin answering 3xx to another 127.0.0.1
        origin gets an ERROR verdict naming the redirect, with either gate, every judge
        and the sub gate alone; nothing reaches the other origin, and the API key header
        goes to the configured origin only. A proxy answering 302 with a user:password@
        Location never receives that URL. A same-origin 302 is not followed either, and
        under auto a redirected /api/tags probe is an ERROR with no fallback to the claude
        CLI or a metered API. A proxy answering CONNECT (an https judge URL through
        https_proxy) with a 3xx is a redirect too, with either gate and the sub gate alone.
        A direct answer of 300, 304, 305, 306 or 399 from the judge origin is an ERROR under
        auto as well, with no fallback (test_X_16_direct_any_3xx_auto)
"""
import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
import socket  # noqa: E402
import stat  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402

# A neutral stand-in for a password in OLLAMA_URL (X-09..X-11).
CRED = "vgq7mk"


def cred_urls():
    """name -> OLLAMA_URL. None of them can reach a server; every one hides CRED."""
    hostport = H.free_port_url()[len("http://"):].split("/")[0]  # 127.0.0.1:<refused port>
    port = hostport.rpartition(":")[2]
    return {
        "no-port": "http://vu:%s@127.0.0.1/api/generate" % CRED,
        "https-no-port": "https://vu:%s@vg-host.invalid/api/generate" % CRED,
        "bad-port": "http://vu:%s@127.0.0.1:abc/api/generate" % CRED,
        "bad-port-nocred": "http://127.0.0.1:abc/api/generate",
        "ipv6": "http://vu:%s@[::1]/api/generate" % CRED,
        "ipv6-port": "http://vu:%s@[::1]:%s/api/generate" % (CRED, port),
        "pct-no-port": "http://vu:%s%%40x@127.0.0.1/api/generate" % CRED,
        "pct-port": "http://vu:%s%%40x@%s/api/generate" % (CRED, hostport),
        "no-scheme": "vu:%s@%s/api/generate" % (CRED, hostport),
    }


def _refused_hostport():
    return H.free_port_url()[len("http://"):].split("/")[0]  # 127.0.0.1:<refused port>


def malformed_urls():
    """name -> OLLAMA_URL that urllib cannot build or send a request for (X-13)."""
    hp = _refused_hostport()
    port = hp.rpartition(":")[2]
    return {
        "ipv6-unclosed": "http://[::1/api/generate",
        "ipv6-junk-after": "http://[::1]x/api/generate",
        "ipv4-in-unclosed-bracket": "http://[127.0.0.1/api/generate",
        "ipv6-unclosed-cred": "http://vu:%s@[::1/api/generate" % CRED,
        "lone-open-bracket": "http://[/api/generate",
        "lone-close-bracket": "http://::1]/api/generate",
        "unclosed-bracket-port": "http://[::1:%s/api/generate" % port,
        "empty-host": "http:///api/generate",
        "empty-host-port": "http://:%s/api/generate" % port,
        "empty-host-cred": "http://vu:%s@/api/generate" % CRED,
        "port-65536": "http://127.0.0.1:65536/api/generate",
        "port-99999-cred": "http://vu:%s@127.0.0.1:99999/api/generate" % CRED,
        "port-huge": "http://127.0.0.1:%s/api/generate" % ("9" * 25),
        "space-in-path": "http://%s/api gen" % hp,
        "space-in-host": "http://127.0.0.1 x:%s/api/generate" % port,
        "space-in-cred": "http://vu:%s x@%s/api/generate" % (CRED, hp),
        "tab": "http://%s/api\tgenerate" % hp,
        "newline-header": "http://%s/api/generate\nX-Injected: 1" % hp,
        "carriage-return": "http://%s/api/generate\r" % hp,
        "del-char": "http://%s/api/\x7fgenerate" % hp,
        "escape-char": "http://%s\x1b/api/generate" % hp,
    }


def malformed_config_urls():
    """name -> OLLAMA_URL the environment cannot carry (NUL): set from the config file."""
    hp = _refused_hostport()
    return {
        "nul-path": "http://%s/api/\x00generate" % hp,
        "nul-host-cred": "http://vu:%s@127.0.0.1\x00x/api/generate" % CRED,
    }


def ambiguous_cred_urls():
    """name -> OLLAMA_URL whose userinfo is ambiguous; each hides CRED (X-14)."""
    hp = _refused_hostport()
    return {
        "noscheme-scheme-in-pw": "vu:%s://x@%s/api/generate" % (CRED, hp),
        "noscheme-pw-is-scheme": "%s://x@%s/api/generate" % (CRED, hp),
        "http-scheme-in-pw": "http://vu:%s://x@%s/api/generate" % (CRED, hp),
        "at-in-pw": "http://vu:%s@x@%s/api/generate" % (CRED, hp),
        "colon-in-pw": "http://vu:%s:y@%s/api/generate" % (CRED, hp),
        "at-and-colon-in-pw": "http://vu:a:%s@b@%s/api/generate" % (CRED, hp),
        "multi-at-noscheme": "a@vu:%s@x@%s/api/generate" % (CRED, hp),
        "noscheme-colon-at": "vu:%s:a@b@%s/api/generate" % (CRED, hp),
        "cred-as-user": "http://%s:x@%s/api/generate" % (CRED, hp),
        "other-scheme": "ftp://vu:%s@%s/api/generate" % (CRED, hp),
        "upper-scheme-in-pw": "HTTP://vu:%s://y@%s/api/generate" % (CRED, hp),
        "slash-query-hash": "vu:%s/?#://z@%s/api/generate" % (CRED, hp),
    }


# Compatibility forms urllib maps to a URL delimiter (NFKC) before it refuses the URL.
FW_AT, SMALL_AT, FW_COLON, FW_SOLIDUS = "＠", "﹫", "：", "／"


def compat_cred_urls():
    """name -> URL whose userinfo delimiters are compatibility characters ('＠' U+FF20,
    '﹫' U+FE6B, '：' U+FF1A, '／' U+FF0F); each hides CRED and ends in /api/generate
    except the two tags-* forms (X-14). tags-*: a '/' in the password of a URL that does
    not end in /api/generate, the case where the auto probe shows the derived /api/tags
    URL."""
    hp = _refused_hostport()
    return {
        "fullwidth-at": "http://vu:%s%s%s/api/generate" % (CRED, FW_AT, hp),
        "small-at": "http://vu:%s%s%s/api/generate" % (CRED, SMALL_AT, hp),
        "fullwidth-colon-and-at": "http://vu%s%s%s%s/api/generate" % (FW_COLON, CRED, FW_AT, hp),
        "fullwidth-colon-ascii-at": "http://vu%s%s@%s/api/generate" % (FW_COLON, CRED, hp),
        "fullwidth-solidus-scheme": "http:%s%svu:%s%s%s/api/generate" % (
            FW_SOLIDUS, FW_SOLIDUS, CRED, FW_AT, hp),
        "fullwidth-solidus-in-pw": "http://vu:%s%sx%s%s/api/generate" % (
            CRED, FW_SOLIDUS, SMALL_AT, hp),
        "fullwidth-scheme": "ｈｔｔｐ%s%s%svu:%s%s%s/api/generate" % (
            FW_COLON, FW_SOLIDUS, FW_SOLIDUS, CRED, FW_AT, hp),
        "noscheme-fullwidth-at": "vu:%s%s%s/api/generate" % (CRED, FW_AT, hp),
        "ascii-at-then-fullwidth-at": "http://a@vu:%s%s%s/api/generate" % (CRED, FW_AT, hp),
        "fullwidth-at-then-ascii-at": "http://vu:%s%sx@%s/api/generate" % (CRED, FW_AT, hp),
        "tags-ascii-slash-in-pw": "http://vu:%s/ab@%s/x" % (CRED, hp),
        "tags-fullwidth-slash-in-pw": "http://vu:%s%sab%s%s/x" % (CRED, FW_SOLIDUS, FW_AT, hp),
    }


# The host every X-15 URL names. It never resolves (.invalid): only the proxy could answer.
PROXY_HOST = "vg-judge.invalid:9"


def proxy_cred_urls():
    """name -> judge URL that carries userinfo hiding CRED (X-15). The pct-* forms use a
    percent-encoded '@' as the only delimiter: %40, and the UTF-8 of the compatibility '@'
    U+FF20 (%EF%BC%A0) and U+FE6B (%EF%B9%AB), upper and lower case. tags-slash-in-pw: the
    auto probe would derive http://vu:<CRED>/api/tags from it (no '@' left)."""
    h = PROXY_HOST
    return {
        "ascii-at": "http://vu:%s@%s/api/generate" % (CRED, h),
        "https-ascii-at": "https://vu:%s@%s/api/generate" % (CRED, h),
        "user-only": "http://%s@%s/api/generate" % (CRED, h),
        "fullwidth-at": "http://vu:%s%s%s/api/generate" % (CRED, FW_AT, h),
        "pct40": "http://vu:%s%%40%s/api/generate" % (CRED, h),
        "https-pct40": "https://vu:%s%%40%s/api/generate" % (CRED, h),
        "pct-fw-at": "http://vu:%s%%EF%%BC%%A0%s/api/generate" % (CRED, h),
        "pct-small-at-lower": "http://vu:%s%%ef%%b9%%ab%s/api/generate" % (CRED, h),
        "tags-slash-in-pw": "http://vu:%s/ab@%s/x" % (CRED, h),
    }


class RecordingProxy:
    """A stand-in for an HTTP proxy on a free 127.0.0.1 port. It records the first line of
    every connection it accepts ('POST http://... HTTP/1.1', or 'CONNECT host:port ...' for
    https) and answers 502. Stopped by close()."""

    def __init__(self):
        self.lines = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.url = "http://127.0.0.1:%d" % self._sock.getsockname()[1]
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                try:
                    conn.settimeout(5)
                    while b"\r\n" not in data and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    conn.sendall(b"HTTP/1.0 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                except OSError:
                    pass
                self.lines.append(data.split(b"\r\n")[0].decode("latin-1") or "<no request line>")

    def env(self):
        return {"http_proxy": self.url, "https_proxy": self.url, "HTTP_PROXY": self.url,
                "HTTPS_PROXY": self.url, "no_proxy": "", "NO_PROXY": ""}

    def close(self):
        self._sock.close()


class RedirectingServer:
    """A judge endpoint (or a proxy) on a free 127.0.0.1 port (X-16). It records the request
    line and headers of every connection, reads the body, and answers `code` with a
    Location of `location`; with location None it answers 502 (the second origin, which
    must never be reached). Stopped by close()."""

    def __init__(self, location=None, code=302):
        self.requests = []
        self.location, self.code = location, code
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self.port = self._sock.getsockname()[1]
        self.url = "http://127.0.0.1:%d" % self.port
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                data = b""
                try:
                    conn.settimeout(5)
                    while b"\r\n\r\n" not in data and len(data) < 65536:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        data += chunk
                    head, _, body = data.partition(b"\r\n\r\n")
                    text = head.decode("latin-1")
                    length = 0
                    for line in text.split("\r\n")[1:]:
                        name, _, value = line.partition(":")
                        if name.strip().lower() == "content-length" and value.strip().isdigit():
                            length = int(value.strip())
                    while len(body) < length:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        body += chunk
                    self.requests.append(text or "<no request line>")
                    if self.location is None:
                        conn.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n"
                                     b"Connection: close\r\n\r\n")
                    else:
                        conn.sendall(("HTTP/1.1 %d Moved\r\nLocation: %s\r\nContent-Length: 0\r\n"
                                      "Connection: close\r\n\r\n"
                                      % (self.code, self.location)).encode("latin-1"))
                except OSError:
                    pass

    def close(self):
        self._sock.close()


# A dummy API key for X-16; it must reach the configured origin and nothing else.
REDIRECT_KEY = "vg-dummy-redirect"
REDIRECT_KEYS = {"VALIDATION_GATE_ANTHROPIC_KEY_ENV": "VG_TEST_KEY",
                 "VALIDATION_GATE_OPENAI_KEY_ENV": "VG_TEST_KEY", "VG_TEST_KEY": REDIRECT_KEY,
                 "VALIDATION_GATE_OPENAI_MODEL": "vg-model"}


def redirect_judges(origin_url):
    """judge -> (OLLAMA_URL, extra env) pointing that judge at origin_url (X-16)."""
    ollama = origin_url + "/api/generate"
    return {
        "ollama": (ollama, {}),
        "auto": (ollama, {}),
        "anthropic": (H.free_port_url(), dict(
            REDIRECT_KEYS, VALIDATION_GATE_ANTHROPIC_URL=origin_url + "/v1/messages")),
        "openai-compatible": (H.free_port_url(), dict(
            REDIRECT_KEYS, VALIDATION_GATE_OPENAI_BASE_URL=origin_url + "/v1")),
    }


def body_notifier(home):
    """A notifier that appends its whole argv (the body included) to <home>/x09-notify.txt."""
    path = os.path.join(home, "x09-notify.py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/python3 -I\nimport os, sys\n"
                 "with open(os.path.join(os.environ['HOME'], 'x09-notify.txt'), 'a') as f:\n"
                 "    f.write(repr(sys.argv[1:]) + '\\n')\n")
    os.chmod(path, stat.S_IRWXU)
    return path


# The CLI the `auto` probe looks for: absent, so `auto` finds no backend.
NO_CLI = {"VALIDATION_GATE_CLAUDE_CLI_CMD": "vg-no-such-cli"}


def judge_off(judge, url):
    """Under `auto`, a URL without userinfo that answers nothing leaves no judge at all, so
    the main gate runs deterministic-only (its evidence check decides; the harness transcript
    has evidence, so it passes) and logs that the deeper check is off. A URL with userinfo
    is refused before any probe: an ERROR, exactly as with a pinned judge."""
    return judge == "auto" and CRED not in url

ODD_VERDICTS = (
    json.dumps({"verdict": "N/A", "reason": "cannot judge", "missing_evidence": ""}),
    json.dumps({"reason": "no verdict field", "missing_evidence": ""}),
    json.dumps({"verdict": "PASSED", "reason": "almost a pass"}),
    json.dumps({"verdict": None}),
    json.dumps({"verdict": ["PASS"]}),
)


class FailClosedPaths(H.GateTestCase):
    # --- X-01 / X-02: one block per turn chain, including the ERROR block ----------

    def error_block_reason(self):
        first = self.run_main(H.PROSE, H.free_port_url(), sid="x01-first")
        self.assertEqual(first.decision, "block")
        self.assertIn("could not verify", first.out["reason"])
        return first.out["reason"]

    def test_X_01(self):
        reason = self.error_block_reason()
        sid = "x01-cont"
        tp = self.transcript(sid, extra_records=[
            H.feedback_record(sid, "Stop hook feedback:\n" + reason)])
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid=sid, transcript_path=tp, stop_hook_active=True)
        self.assertEqual(run.decision, "pass", "the gate re-blocked its own ERROR continuation")
        self.assertEqual(srv.count, 0, "the continuation was judged again")

    def test_X_02(self):
        sid = "x02"
        tp = self.transcript(sid, extra_records=[H.feedback_record(sid, H.SIBLING_FEEDBACK)])
        run = self.run_main(H.PROSE, H.free_port_url(), sid=sid, transcript_path=tp,
                            stop_hook_active=True)
        self.assertEqual(run.decision, "block")
        self.assertIn("could not verify", run.out["reason"])

    # --- X-03 / X-04: the verdict must be PASS or FAIL ----------------------------------

    def test_X_03_main(self):
        for i, text in enumerate(ODD_VERDICTS):
            srv = self.ollama("custom", response_text=text)
            run = self.run_main(H.PROSE, srv.url, sid="x03m-%d" % i)
            self.assertEqual(srv.count, 1, text)
            self.assertEqual(run.decision, "block", "fail open on %s" % text)
            self.assertIn("could not verify", run.out["reason"], text)
            self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["verdict"],
                             "ERROR", text)

    def test_X_03_sub(self):
        text = ODD_VERDICTS[0]
        srv = self.ollama("custom", response_text=text)
        closed = self.run_sub(H.PROSE, srv.url, sid="x03s-closed",
                              env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
        self.assertEqual(closed.decision, "block")
        self.assertIn("SUBAGENT COMPLETION GATE could not verify this report", closed.out["reason"])
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"], "ERROR")
        default = self.run_sub(H.PROSE, srv.url, sid="x03s-open")
        self.assertEqual(default.decision, "pass")
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"], "ERROR")

    def test_X_03_other_backends(self):
        """The non-Ollama backends share the parser: an odd verdict is ERROR there too."""
        body = ("import json; out = {}\n"
                "for b in ('claude-cli', 'anthropic', 'openai-compatible'):\n"
                "    g._GENERATORS[b] = lambda prompt, t: %r\n"
                "    out[b] = g.call_other_judge(b, 'prompt')['verdict']\n"
                "print(json.dumps(out))" % ODD_VERDICTS[0])
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        self.assertEqual(json.loads(out.strip().splitlines()[-1]),
                         {"claude-cli": "ERROR", "anthropic": "ERROR", "openai-compatible": "ERROR"})

    def test_X_04(self):
        for word, want in (("pass", "pass"), (" Pass ", "pass"), ("fail", "block")):
            srv = self.ollama("custom", response_text=json.dumps(
                {"verdict": word, "reason": "case test", "missing_evidence": "x"}))
            run = self.run_main(H.PROSE, srv.url, sid="x04-%s" % word.strip().lower())
            self.assertEqual(run.decision, want, word)

    # --- X-05: non-integer timeouts never crash a gate ---------------------------------

    def test_X_05_env(self):
        srv = self.ollama("FAIL")
        for value in ("60.0", "60s", "abc", "nan", "1e999"):
            run = self.run_main(H.PROSE, srv.url, sid="x05e-%s" % value.replace(".", "_"),
                                env_extra={"OLLAMA_VERIFIER_TIMEOUT_S": value})
            self.assertEqual(run.decision, "block", value)
            sub = self.run_sub(H.PROSE, srv.url, sid="x05s-%s" % value.replace(".", "_"),
                               env_extra={"SUBAGENT_GATE_TIMEOUT_S": value})
            self.assertEqual(sub.decision, "block", value)

    def test_X_05_confirmer(self):
        """GEMINI_VERIFIER_TIMEOUT_S is read after a local FAIL; a float must not crash."""
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="x05c", env_extra={
            "GEMINI_VERIFIER_CONFIRM": "1", "FAKE_AGY_MODE": "PASS",
            "GEMINI_VERIFIER_TIMEOUT_S": "45.0"})
        self.assertEqual(run.decision, "pass")  # the confirmer PASS overturned the local FAIL

    def test_X_05_config_file(self):
        cfg = os.path.join(self.home, ".claude", "validation-gate", "config.json")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump({"OLLAMA_VERIFIER_TIMEOUT_S": 60.0, "SUBAGENT_GATE_TIMEOUT_S": 45.5}, fh)
        os.chmod(cfg, 0o600)
        srv = self.ollama("FAIL")
        self.assertEqual(self.run_main(H.PROSE, srv.url, sid="x05f-main").decision, "block")
        self.assertEqual(self.run_sub(H.PROSE, srv.url, sid="x05f-sub").decision, "block")

    # --- X-06: an HTTP error status is not "unreachable" --------------------------------

    def test_X_06(self):
        srv = self.ollama("http500")
        run = self.run_main(H.PROSE, srv.url, sid="x06")
        self.assertEqual(run.decision, "block")
        v = H.latest_verdict(self.home, "completion")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        self.assertIn("returned HTTP 500", v["reason"])
        self.assertNotIn("unreachable", v["reason"])
        self.assertNotIn(H.BODY_SENTINEL, run.stdout)

    # --- X-07: the hint names the config file in use --------------------------------------

    def test_X_07(self):
        admin = os.path.join(self.gov, "validation-gate.json")
        with open(admin, "w", encoding="utf-8") as fh:
            json.dump({"OLLAMA_VERIFIER_MODEL": H.DEFAULT_MODEL}, fh)
        os.chmod(admin, 0o644)
        run = self.run_main(H.PROSE, H.free_port_url(), sid="x07")
        self.assertEqual(run.decision, "block")
        self.assertIn("keys in %s." % admin, run.out["reason"])
        self.assertNotIn("~/.claude}/validation-gate/config.json", run.out["reason"])

    # --- X-08: credentials in OLLAMA_URL never reach a message, log or verdict ----------

    def test_X_08(self):
        marker = "vg-cred-marker-0x51"
        for mode in ("refused", "http500"):
            if mode == "refused":
                port_url = H.free_port_url()
            else:
                port_url = self.ollama("http500").url
            url = port_url.replace("http://", "http://vguser:%s@" % marker)
            main = self.run_main(H.PROSE, url, sid="x08m-" + mode)
            self.assertEqual(main.decision, "block", mode)
            self.assertIn("could not verify", main.out["reason"], mode)
            sub = self.run_sub(H.PROSE, url, sid="x08s-" + mode,
                               env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
            self.assertEqual(sub.decision, "block", mode)
            for run in (main, sub):
                self.assertNotIn(marker, run.stdout + run.stderr, mode)
        self.assertEqual(H.files_containing(self.home, marker), [])

    # --- X-09: URLs urllib cannot open, both gates, both judges --------------------------

    def assertNoCred(self, runs):
        for name, run in runs:
            self.assertEqual(run.rc, 0, name)
            self.assertNotIn(CRED, run.stdout + run.stderr, name)
            self.assertNotIn("Traceback", run.stderr, name)
        self.assertEqual(H.files_containing(self.home, CRED), [])

    def x09(self, judge):
        env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge)
        runs = []
        for name, url in cred_urls().items():
            tag = "x09%s-%s" % (judge[0], name)
            main = self.run_main(H.PROSE, url, sid=tag + "-m", env_extra=env)
            self.assertMainOutcome(main, judge, url, name)
            closed = self.run_sub(H.PROSE, url, sid=tag + "-sc",
                                  env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            self.assertEqual(closed.decision, "block", name)
            self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
            self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"],
                             "ERROR", name)
            opened = self.run_sub(H.PROSE, url, sid=tag + "-so", env_extra=env)
            self.assertEqual(opened.decision, "pass", name)
            runs += [(name, main), (name + "/sub-closed", closed), (name + "/sub-open", opened)]
        self.assertNoCred(runs)

    def assertMainOutcome(self, main, judge, url, name):
        v = H.latest_verdict(self.home, "completion")["verdict"]
        if judge_off(judge, url):
            self.assertEqual((main.decision, v["verdict"], v["judge"]), ("pass", "PASS", "off"),
                             name)
            self.assertIn("deeper check off: no judge backend available", self.log(), name)
            return
        self.assertEqual(main.decision, "block", name)
        self.assertIn("could not verify", main.out["reason"], name)
        self.assertEqual(v["verdict"], "ERROR", name)

    def test_X_09_auto(self):
        self.x09("auto")

    def test_X_09_ollama(self):
        self.x09("ollama")

    def test_X_09_failopen_notify(self):
        notifier = body_notifier(self.home)
        runs = []
        notified = 0
        for judge in ("auto", "ollama"):
            for name, url in cred_urls().items():
                run = self.run_main(H.PROSE, url, sid="x09n%s-%s" % (judge[0], name),
                                    env_extra=dict(NO_CLI, VALIDATION_GATE_JUDGE=judge,
                                                   COMPLETION_GATE_FAIL_CLOSED="0",
                                                   VALIDATION_GATE_NOTIFY=notifier))
                self.assertEqual(run.decision, "pass", name)
                runs.append((judge + "/" + name, run))
                # deterministic-only is not an outage: nothing to notify
                notified += 0 if judge_off(judge, url) else 1
        with open(os.path.join(self.home, "x09-notify.txt"), encoding="utf-8") as fh:
            notes = fh.read()
        self.assertEqual(notes.count("\n"), notified)
        self.assertNotIn(CRED, notes)
        self.assertNoCred(runs)

    def test_X_09_units(self):
        """Each layer on its own: _http_json raises only JudgeError, ollama_has_model never
        raises, and neither reason holds the password."""
        body = ("import json; out = []\n"
                "for u in %r:\n"
                "    try:\n"
                "        g._http_json(u, None, {}, 2, method='GET'); out.append('no error')\n"
                "    except g.JudgeError as e:\n"
                "        out.append(e.reason)\n"
                "def boom(*a, **k):\n"
                "    raise RuntimeError('vu:%s@host')\n"
                "g._http_json = boom\n"
                "out.append(g.ollama_has_model('http://127.0.0.1/api/generate', 'm', 2))\n"
                "out.append(g.ollama_has_model('http://vu:%s@127.0.0.1/api/generate', 'm', 2))\n"
                "print(json.dumps(out))"
                % (sorted(u for u in cred_urls().values() if "://" in u), CRED, CRED))
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        got = json.loads(out.strip().splitlines()[-1])
        self.assertNotIn("no error", got)
        # The never-raises guard, on a URL without userinfo: since 0.3.5 a URL with
        # userinfo is refused before _http_json is reached (X-15).
        self.assertEqual(got[-2][0], False)
        self.assertIn("probe failed (RuntimeError)", got[-2][1])
        self.assertEqual(got[-1][0], False)
        self.assertIn("holds a user:password@ part", got[-1][1])
        self.assertNotIn(CRED, out + err)

    # --- X-13 / X-14: malformed and ambiguous OLLAMA_URLs, both gates, both judges -------

    def url_matrix(self, urls, judge, via_config=False, url_var=None, env_more=None):
        """Run every URL through the main gate (fail closed and fail open with a notifier)
        and the subagent gate (fail closed and fail open with a notifier). Every run prints
        its documented ERROR decision with rc 0; CRED reaches no output, file or notifier.
        url_var: the URL goes in that variable instead of OLLAMA_URL (a refused port)."""
        notifier = body_notifier(self.home)
        runs = []
        for name, url in urls.items():
            tag = "m%s%s-%s" % (judge[0], "c" if via_config else "e", name)
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge, **(env_more or {}))
            if url_var:
                env[url_var] = url
                url = H.free_port_url()
            main = self._run_url("main", url, tag + "-m", env, via_config)
            self.assertMainOutcome(main, judge, env[url_var] if url_var else url, name)
            fopen = self._run_url("main", url, tag + "-mo", dict(
                env, COMPLETION_GATE_FAIL_CLOSED="0", VALIDATION_GATE_NOTIFY=notifier), via_config)
            self.assertEqual(fopen.decision, "pass", name)
            closed = self._run_url("sub", url, tag + "-sc",
                                   dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"), via_config)
            self.assertEqual(closed.decision, "block", name)
            self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
            self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"],
                             "ERROR", name)
            opened = self._run_url("sub", url, tag + "-so",
                                   dict(env, VALIDATION_GATE_NOTIFY=notifier), via_config)
            self.assertEqual(opened.decision, "pass", name)
            runs += [(name, main), (name + "/fail-open", fopen), (name + "/sub-closed", closed),
                     (name + "/sub-open", opened)]
        notes = os.path.join(self.home, "x09-notify.txt")
        if os.path.exists(notes):
            with open(notes, encoding="utf-8", errors="replace") as fh:
                self.assertNotIn(CRED, fh.read())
        self.assertNoCred(runs)

    def _run_url(self, which, url, sid, env_extra, via_config):
        if not via_config:
            run = self.run_main if which == "main" else self.run_sub
            return run(H.PROSE, url, sid=sid, env_extra=env_extra)
        cfg = os.path.join(self.home, ".claude", "validation-gate", "config.json")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        with open(cfg, "w", encoding="utf-8") as fh:
            json.dump({"OLLAMA_URL": url}, fh)
        os.chmod(cfg, 0o600)
        env = self.env(H.free_port_url(), **env_extra)
        del env["OLLAMA_URL"]
        main_tp = self.transcript(sid)
        try:
            if which == "main":
                payload = H.main_payload(sid, main_tp, H.PROSE)
                return H.run_gate(self.home, self.gov, H.MAIN_GATE, payload, env)
            agent_tp = H.write_transcript(self.home, sid, "sdk-cli", file_sid=sid + "-agent",
                                          sub="-agent")
            payload = H.sub_payload(sid, main_tp, agent_tp, H.PROSE)
            return H.run_gate(self.home, self.gov, H.SUB_GATE, payload, env)
        finally:
            os.remove(cfg)  # the test's own input holds CRED; only what the gates wrote counts

    def test_X_13_auto(self):
        self.url_matrix(malformed_urls(), "auto")

    def test_X_13_ollama(self):
        self.url_matrix(malformed_urls(), "ollama")

    def test_X_13_config_nul(self):
        for judge in ("auto", "ollama"):
            self.url_matrix(malformed_config_urls(), judge, via_config=True)

    def test_X_14_auto(self):
        self.url_matrix(ambiguous_cred_urls(), "auto")

    def test_X_14_ollama(self):
        self.url_matrix(ambiguous_cred_urls(), "ollama")

    def test_X_14_units(self):
        """_redact_url and _scrub on their own: the password never survives, the host does."""
        amb = ambiguous_cred_urls()
        urls = sorted(amb.values()) + sorted(cred_urls().values())
        body = ("import json\n"
                "print(json.dumps([[g._redact_url(u), g._scrub('x ' + u + ' y', u)] for u in %r]))"
                % (urls,))
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        got = json.loads(out.strip().splitlines()[-1])
        for u, (shown, scrubbed) in zip(urls, got):
            self.assertNotIn(CRED, shown, u)
            self.assertNotIn(CRED, scrubbed, u)
            self.assertTrue(shown.endswith(u.rpartition("@")[2]), (u, shown))  # the host stays
        hp = amb["at-in-pw"].rpartition("@")[2]
        self.assertEqual(got[urls.index(amb["at-in-pw"])][0], "http://" + hp)
        self.assertEqual(got[urls.index(amb["noscheme-scheme-in-pw"])][0], hp)
        self.assertEqual(got[urls.index(amb["upper-scheme-in-pw"])][0], "HTTP://" + hp)

    def test_X_14_compat_auto(self):
        self.url_matrix(compat_cred_urls(), "auto")

    def test_X_14_compat_ollama(self):
        self.url_matrix(compat_cred_urls(), "ollama")

    def test_X_14_compat_metered(self):
        """The same URLs as the Anthropic URL and the OpenAI-compatible base URL. The key
        variable is a test-only name holding a dummy value; nothing can connect."""
        key = {"VALIDATION_GATE_ANTHROPIC_KEY_ENV": "VG_TEST_KEY",
               "VALIDATION_GATE_OPENAI_KEY_ENV": "VG_TEST_KEY", "VG_TEST_KEY": "vg-dummy",
               "VALIDATION_GATE_OPENAI_MODEL": "vg-model"}
        self.url_matrix(compat_cred_urls(), "anthropic", url_var="VALIDATION_GATE_ANTHROPIC_URL",
                        env_more=key)
        self.url_matrix(compat_cred_urls(), "openai-compatible",
                        url_var="VALIDATION_GATE_OPENAI_BASE_URL", env_more=key)

    def test_X_14_compat_units(self):
        """_redact_url, _scrub, _http_json and ollama_has_model on compatibility delimiters:
        the URL is judged in its NFKC form (the form urllib checks), so the password never
        survives and the host does."""
        urls = compat_cred_urls()
        body = ("import json; out = []\n"
                "for u in %r:\n"
                "    row = [g._redact_url(u), g._scrub('x ' + u + ' y', u)]\n"
                "    try:\n"
                "        g._http_json(u, None, {}, 2, method='GET'); row.append('no error')\n"
                "    except g.JudgeError as e:\n"
                "        row.append(e.reason)\n"
                "    row.append(list(g.ollama_has_model(u, 'm', 2)))\n"
                "    out.append(row)\n"
                "print(json.dumps(out))" % (list(urls.values()),))
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        self.assertNotIn(CRED, out + err)
        got = dict(zip(urls, json.loads(out.strip().splitlines()[-1])))
        for name, (shown, scrubbed, http_reason, probe) in got.items():
            self.assertNotEqual(http_reason, "no error", name)
            self.assertEqual(probe[0], False, name)
            tail = urls[name].replace(FW_AT, "@").replace(SMALL_AT, "@").rpartition("@")[2]
            self.assertTrue(shown.endswith(tail), (name, shown))  # the host stays
        self.assertEqual(got["fullwidth-at"][0], "http://" + urls["fullwidth-at"].rpartition(FW_AT)[2])
        self.assertEqual(got["fullwidth-scheme"][0],
                         "http://" + urls["fullwidth-scheme"].rpartition(FW_AT)[2])
        self.assertEqual(got["noscheme-fullwidth-at"][0],
                         urls["noscheme-fullwidth-at"].rpartition(FW_AT)[2])
        # A password in fullwidth letters: _scrub matches the exception text in NFKC form,
        # so neither the raw nor the normalized password survives.
        fw_cred = "".join(chr(ord(c) + 0xFEE0) for c in CRED)
        fw_url = "http://vu:%s@%s/api/generate" % (fw_cred, _refused_hostport())
        body = "print(ascii(g._scrub('netloc %%r refused' %% %r, %r)))" % (fw_url, fw_url)
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        self.assertIn("<redacted>", out)
        self.assertNotIn(CRED, out)
        self.assertNotIn(ascii(fw_cred)[1:-1], out)
        # A password holding a percent-encoded compatibility '@' (%EF%BC%A0, U+FF20), and
        # exception text holding its decoded form: only the NFKC of the percent-decoded
        # userinfo ('vu:<CRED>@tail') matches the NFKC exception text.
        pct_url = "http://vu:%s%%EF%%BC%%A0tail@%s/api/generate" % (CRED, _refused_hostport())
        text = "netloc 'vu:%s%stail@127.0.0.1:1' refused" % (CRED, FW_AT)
        body = "print(ascii(g._scrub(%r, %r)))" % (text, pct_url)
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        self.assertIn("<redacted>", out)
        self.assertNotIn(CRED, out)

    # --- X-15: a judge URL with userinfo is refused, nothing is sent (proxy listener) ------

    def recording_proxy(self):
        proxy = RecordingProxy()
        self.addCleanup(proxy.close)
        return proxy

    def test_X_15_proxy_control(self):
        """Non-vacuity: with the proxy variables set, a judge URL WITHOUT userinfo does reach
        the listener (a POST request line over http, a CONNECT over https, the auto probe's
        GET), so 'nothing reached the proxy' below is a real observation. A URL with userinfo
        in the same environment reaches nothing, and the block names the refusal."""
        proxy = self.recording_proxy()
        env = dict(NO_CLI, **proxy.env())
        # auto: the probe reaches the proxy, finds no judge, and runs deterministic-only
        for sid, url, judge, want in (
                ("x15c-h", "http://%s/api/generate" % PROXY_HOST, "ollama", "block"),
                ("x15c-s", "https://%s/api/generate" % PROXY_HOST, "ollama", "block"),
                ("x15c-a", "http://%s/api/generate" % PROXY_HOST, "auto", "pass")):
            run = self.run_main(H.PROSE, url, sid=sid,
                                env_extra=dict(env, VALIDATION_GATE_JUDGE=judge))
            self.assertEqual(run.decision, want, sid)
        self.assertEqual([line.split(" ")[:2] for line in proxy.lines],
                         [["POST", "http://%s/api/generate" % PROXY_HOST],
                          ["CONNECT", PROXY_HOST],
                          ["GET", "http://%s/api/tags" % PROXY_HOST]])
        del proxy.lines[:]
        run = self.run_main(H.PROSE, proxy_cred_urls()["ascii-at"], sid="x15c-cred",
                            env_extra=dict(env, VALIDATION_GATE_JUDGE="ollama"))
        self.assertEqual(run.decision, "block")
        self.assertIn("holds a user:password@ part", run.out["reason"])
        self.assertIn("http://%s/api/generate refused" % PROXY_HOST, run.out["reason"])
        self.assertNotIn(CRED, run.stdout + run.stderr)
        self.assertEqual(proxy.lines, [])

    def _x15(self, judge, url_var=None, env_more=None):
        proxy = self.recording_proxy()
        self.url_matrix(proxy_cred_urls(), judge, url_var=url_var,
                        env_more=dict(proxy.env(), **(env_more or {})))
        self.assertEqual(proxy.lines, [], "a request reached the proxy")

    def test_X_15_proxy_auto(self):
        self._x15("auto")

    def test_X_15_proxy_ollama(self):
        self._x15("ollama")

    def test_X_15_auto_no_fallback(self):
        """Under auto, an OLLAMA_URL with userinfo is an ERROR: the probe sends nothing and
        auto does not move on to a logged-in claude CLI (the fake one would answer PASS)."""
        proxy = self.recording_proxy()
        env = dict(proxy.env(), VALIDATION_GATE_JUDGE="auto", FAKE_CLAUDE_MODE="PASS",
                   PATH=H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin")
        # Control: the same setup without userinfo falls back to the CLI, which passes it.
        ctrl = self.run_main(H.PROSE, "http://%s/api/generate" % PROXY_HOST, sid="x15n-ctrl",
                             ancestry="plain", env_extra=env)
        self.assertEqual(ctrl.decision, "pass")
        n_calls = len(H.read_jsonl(self.home, "claude-calls.log") or [])
        self.assertGreater(n_calls, 0)
        del proxy.lines[:]
        url = proxy_cred_urls()["ascii-at"]
        main = self.run_main(H.PROSE, url, sid="x15n-m", ancestry="plain", env_extra=env)
        self.assertEqual(main.decision, "block")
        self.assertIn("holds a user:password@ part", main.out["reason"])
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["verdict"], "ERROR")
        sub = self.run_sub(H.PROSE, url, sid="x15n-s", ancestry="plain",
                           env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
        self.assertEqual(sub.decision, "block")
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"], "ERROR")
        self.assertEqual(len(H.read_jsonl(self.home, "claude-calls.log") or []), n_calls,
                         "auto fell back to the claude CLI")
        self.assertEqual(proxy.lines, [])
        self.assertNoCred([("main", main), ("sub", sub)])

    def test_X_15_proxy_metered(self):
        """VALIDATION_GATE_ANTHROPIC_URL and VALIDATION_GATE_OPENAI_BASE_URL. The key variable
        is a test-only name holding a dummy value."""
        key = {"VALIDATION_GATE_ANTHROPIC_KEY_ENV": "VG_TEST_KEY",
               "VALIDATION_GATE_OPENAI_KEY_ENV": "VG_TEST_KEY", "VG_TEST_KEY": "vg-dummy",
               "VALIDATION_GATE_OPENAI_MODEL": "vg-model"}
        self._x15("anthropic", url_var="VALIDATION_GATE_ANTHROPIC_URL", env_more=key)
        self._x15("openai-compatible", url_var="VALIDATION_GATE_OPENAI_BASE_URL", env_more=key)

    def test_X_15_units(self):
        """The refusal comes before any request is built: with urllib's Request and urlopen
        replaced by functions that record a call, ollama_request, _http_json and
        ollama_has_model refuse every URL with userinfo and call neither; a percent-encoded
        '@' is a userinfo delimiter for _redact_url and _scrub; URLs without userinfo
        (the defaults, a '%' escape in the path) are not refused."""
        urls = proxy_cred_urls()
        body = ("import json; calls = []\n"
                "def rec(*a, **k):\n"
                "    calls.append(1); raise RuntimeError('called')\n"
                "g.urllib.request.Request = rec; g.urllib.request.urlopen = rec; g.judge_urlopen = rec\n"
                "out = {}\n"
                "for name, u in %r.items():\n"
                "    row = [g._redact_url(u), g._scrub('x ' + u + ' y', u),\n"
                "           g.ollama_request(u, b'{}')[1]]\n"
                "    try:\n"
                "        g._http_json(u, None, {}, 2, method='GET'); row.append('no error')\n"
                "    except g.JudgeError as e:\n"
                "        row.append(e.reason)\n"
                "    row.append(list(g.ollama_has_model(u, 'm', 2)))\n"
                "    out[name] = row\n"
                "clean = [g._split_userinfo(u)[1] for u in (g.OLLAMA_URL, g.ANTHROPIC_URL,\n"
                "         g.OPENAI_BASE_URL, 'http://127.0.0.1:1/a%%41/api/generate')]\n"
                "print(json.dumps([out, clean, len(calls)]))" % (urls,))
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        env = H.gate_env(self.home, H.free_port_url())
        del env["OLLAMA_URL"]  # the module defaults are checked as well
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code), env, self.home)
        self.assertEqual(rc, 0, err[-600:])
        self.assertNotIn(CRED, out + err)
        got, clean, calls = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(calls, 0, "a request was built or sent for a URL with userinfo")
        self.assertEqual(clean, ["", "", "", ""])
        for name, (shown, scrubbed, req_reason, http_reason, probe) in got.items():
            self.assertTrue(shown.endswith(PROXY_HOST + urls[name].rpartition(PROXY_HOST)[2]),
                            (name, shown))  # the host stays
            for reason in (req_reason, http_reason, probe[1]):
                self.assertIn("holds a user:password@ part", reason or "", name)
            self.assertEqual(probe[0], False, name)
        self.assertEqual(got["pct40"][0], "http://%s/api/generate" % PROXY_HOST)
        self.assertEqual(got["pct-fw-at"][0], "http://%s/api/generate" % PROXY_HOST)
        self.assertEqual(got["https-pct40"][0], "https://%s/api/generate" % PROXY_HOST)

    # --- X-16: a redirect is never followed (both gates, every judge) -------------------

    def redirect_pair(self, code=302):
        """(origin, other): origin answers `code` with a Location on other's origin."""
        other = RedirectingServer()
        self.addCleanup(other.close)
        origin = RedirectingServer(location=other.url + "/elsewhere", code=code)
        self.addCleanup(origin.close)
        return origin, other

    def test_X_16_cross_origin(self):
        """The configured judge origin answers 302 to another 127.0.0.1 origin. With either
        gate and every judge: nothing reaches the other origin, the API key is sent to the
        configured origin only, and the verdict is an ERROR naming the redirect."""
        origin, other = self.redirect_pair()
        for judge, (url, extra) in redirect_judges(origin.url).items():
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge, **extra)
            n0 = len(origin.requests)
            main = self.run_main(H.PROSE, url, sid="x16-%s-m" % judge, env_extra=env)
            self.assertEqual(main.rc, 0, judge)
            self.assertEqual(main.decision, "block", judge)
            v = H.latest_verdict(self.home, "completion")["verdict"]
            self.assertEqual(v["verdict"], "ERROR", judge)
            sub = self.run_sub(H.PROSE, url, sid="x16-%s-s" % judge,
                               env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            self.assertEqual(sub.rc, 0, judge)
            self.assertEqual(sub.decision, "block", judge)
            sv = H.latest_verdict(self.home, "subagent")["verdict"]
            self.assertEqual(sv["verdict"], "ERROR", judge)
            for got in (v, sv):
                self.assertIn("(a redirect, not followed)", got["reason"], judge)
            self.assertGreater(len(origin.requests), n0, judge)  # the origin was asked
            if judge in ("anthropic", "openai-compatible"):
                self.assertTrue(all(REDIRECT_KEY in r for r in origin.requests[n0:]), judge)
            for run in (main, sub):
                self.assertNotIn("/elsewhere", run.stdout + run.stderr, judge)
                self.assertNotIn("Traceback", run.stderr, judge)
        self.assertEqual(other.requests, [], "a request followed the redirect")

    def test_X_16_credentialed_location_via_proxy(self):
        """A proxy answers the judge request with a 302 whose Location holds a
        user:password@ part. Neither gate follows it, so that URL is never sent: the proxy
        sees exactly one request per gate run, and none holds CRED."""
        proxy = RedirectingServer(location="http://vu:%s@%s/api/generate" % (CRED, PROXY_HOST))
        self.addCleanup(proxy.close)
        env = dict(NO_CLI, VALIDATION_GATE_JUDGE="ollama", http_proxy=proxy.url,
                   HTTP_PROXY=proxy.url, no_proxy="", NO_PROXY="")
        url = "http://%s/api/generate" % PROXY_HOST
        main = self.run_main(H.PROSE, url, sid="x16p-m", env_extra=env)
        sub = self.run_sub(H.PROSE, url, sid="x16p-s",
                           env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
        for run in (main, sub):
            self.assertEqual(run.decision, "block")
        self.assertEqual([r.split("\r\n")[0].split(" ")[:2] for r in proxy.requests],
                         [["POST", url], ["POST", url]])
        self.assertFalse(any(CRED in r for r in proxy.requests), "the Location was followed")
        self.assertNoCred([("main", main), ("sub", sub)])

    def test_X_16_same_origin(self):
        """A 302 to another path on the SAME origin is not followed either: with either
        gate and judges ollama and anthropic, the origin gets exactly one request per gate
        run, never one for the Location's path, and the verdict is an ERROR naming the
        redirect."""
        origin = RedirectingServer()
        self.addCleanup(origin.close)
        origin.location = origin.url + "/elsewhere"
        judges = redirect_judges(origin.url)
        runs = 0
        for judge in ("ollama", "anthropic"):
            url, extra = judges[judge]
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge, **extra)
            main = self.run_main(H.PROSE, url, sid="x16o-%s-m" % judge, env_extra=env)
            sub = self.run_sub(H.PROSE, url, sid="x16o-%s-s" % judge,
                               env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            runs += 2
            for run, kind in ((main, "completion"), (sub, "subagent")):
                self.assertEqual(run.rc, 0, judge)
                self.assertEqual(run.decision, "block", judge)
                v = H.latest_verdict(self.home, kind)["verdict"]
                self.assertEqual(v["verdict"], "ERROR", judge)
                self.assertIn("(a redirect, not followed)", v["reason"], judge)
        self.assertEqual(len(origin.requests), runs)
        self.assertFalse(any("/elsewhere" in r.split("\r\n")[0] for r in origin.requests),
                         "the same-origin Location was requested")

    def test_X_16_auto_no_fallback(self):
        """Under auto, a 3xx on the /api/tags probe is an ERROR, as a URL with userinfo is:
        auto does not fall back to a metered API (opted in, key set) or to a logged-in
        claude CLI, either of which would answer PASS here. Control: the same setup whose
        probe gets a plain HTTP 502 does fall back."""
        api = self.chat_api("anthropic", "PASS")
        origin, other = self.redirect_pair()
        env = dict(VALIDATION_GATE_JUDGE="auto", VALIDATION_GATE_ALLOW_METERED="1",
                   VALIDATION_GATE_ANTHROPIC_URL=api.url, FAKE_CLAUDE_MODE="PASS",
                   PATH=H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin")
        env.update(REDIRECT_KEYS)  # a test-only key variable holding a dummy value
        # Control: the second origin answers 502 (no redirect), so auto falls back.
        ctrl = self.run_main(H.PROSE, other.url + "/api/generate", sid="x16f-ctrl",
                             ancestry="plain", env_extra=env)
        self.assertEqual(ctrl.decision, "pass")
        calls = (api.count, len(H.read_jsonl(self.home, "claude-calls.log") or []))
        self.assertGreater(sum(calls), 0, "the control did not fall back")
        url = origin.url + "/api/generate"
        main = self.run_main(H.PROSE, url, sid="x16f-m", ancestry="plain", env_extra=env)
        self.assertEqual(main.decision, "block")
        v = H.latest_verdict(self.home, "completion")["verdict"]
        self.assertEqual(v["verdict"], "ERROR")
        self.assertIn("(a redirect, not followed)", v["reason"])
        sub = self.run_sub(H.PROSE, url, sid="x16f-s", ancestry="plain",
                           env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
        self.assertEqual(sub.decision, "block")
        sv = H.latest_verdict(self.home, "subagent")["verdict"]
        self.assertEqual(sv["verdict"], "ERROR")
        self.assertIn("(a redirect, not followed)", sv["reason"])
        self.assertEqual((api.count, len(H.read_jsonl(self.home, "claude-calls.log") or [])),
                         calls, "auto fell back after a redirected probe")
        self.assertEqual(len(origin.requests), 2)  # one probe per gate, nothing followed

    def test_X_16_direct_any_3xx_auto(self):
        """The judge origin itself answers 300, 304, 305, 306 or 399 (not only the five
        codes urllib follows). Under auto, with a logged-in claude CLI and a metered API
        both available (either would answer PASS here), both gates block with an ERROR
        naming the status, nothing falls back, and nothing reaches the Location."""
        api = self.chat_api("anthropic", "PASS")
        env = dict(VALIDATION_GATE_JUDGE="auto", VALIDATION_GATE_ALLOW_METERED="1",
                   VALIDATION_GATE_ANTHROPIC_URL=api.url, FAKE_CLAUDE_MODE="PASS",
                   PATH=H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin")
        env.update(REDIRECT_KEYS)  # a test-only key variable holding a dummy value
        for code in (300, 304, 305, 306, 399):
            origin, other = self.redirect_pair(code)
            calls = (api.count, len(H.read_jsonl(self.home, "claude-calls.log") or []))
            url = origin.url + "/api/generate"
            main = self.run_main(H.PROSE, url, sid="x16d%d-m" % code, ancestry="plain",
                                 env_extra=env)
            v = H.latest_verdict(self.home, "completion")["verdict"]
            sub = self.run_sub(H.PROSE, url, sid="x16d%d-s" % code, ancestry="plain",
                               env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            sv = H.latest_verdict(self.home, "subagent")["verdict"]
            for run, got in ((main, v), (sub, sv)):
                self.assertEqual(run.rc, 0, code)
                self.assertEqual(run.decision, "block", code)
                self.assertEqual(got["verdict"], "ERROR", code)
                self.assertRegex(got["reason"], r"HTTP %d\b.*\(a redirect, not followed\)" % code,
                                 code)
                self.assertNotIn("Traceback", run.stderr, code)
            self.assertEqual((api.count, len(H.read_jsonl(self.home, "claude-calls.log") or [])),
                             calls, "auto fell back after HTTP %d" % code)
            self.assertEqual(other.requests, [], "HTTP %d was followed" % code)

    def test_X_16_https_proxy_connect_redirect(self):
        """An https judge URL through an https_proxy that answers CONNECT with a 3xx is a
        redirect like any other: an ERROR naming it, with either gate and judges ollama and
        anthropic, and under auto no fallback to the claude CLI or a metered API (either
        would answer PASS here). The proxy only ever sees CONNECT lines."""
        proxy = RedirectingServer(location="http://vu:%s@%s/x" % (CRED, PROXY_HOST))
        self.addCleanup(proxy.close)
        api = self.chat_api("anthropic", "PASS")
        penv = {"https_proxy": proxy.url, "HTTPS_PROXY": proxy.url, "no_proxy": "", "NO_PROXY": ""}
        url = "https://%s/api/generate" % PROXY_HOST
        runs = []
        for judge in ("ollama", "anthropic", "auto"):
            env = dict(penv, VALIDATION_GATE_JUDGE=judge, FAKE_CLAUDE_MODE="PASS",
                       VALIDATION_GATE_ALLOW_METERED="1",
                       VALIDATION_GATE_ANTHROPIC_URL="https://%s/v1/messages" % PROXY_HOST,
                       PATH=H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin")
            env.update(REDIRECT_KEYS)  # a test-only key variable holding a dummy value
            main = self.run_main(H.PROSE, url, sid="x16c-%s-m" % judge, ancestry="plain",
                                 env_extra=env)
            sub = self.run_sub(H.PROSE, url, sid="x16c-%s-s" % judge, ancestry="plain",
                               env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            for run, kind in ((main, "completion"), (sub, "subagent")):
                self.assertEqual(run.decision, "block", judge)
                v = H.latest_verdict(self.home, kind)["verdict"]
                self.assertEqual(v["verdict"], "ERROR", judge)
                self.assertIn("(a redirect, not followed)", v["reason"], judge)
            runs += [(judge + "/main", main), (judge + "/sub", sub)]
        self.assertEqual(api.count, 0, "a metered API judged the claim")
        self.assertEqual(H.read_jsonl(self.home, "claude-calls.log") or [], [],
                         "the claude CLI judged the claim")
        self.assertTrue(proxy.requests)
        self.assertTrue(all(r.startswith("CONNECT ") for r in proxy.requests), proxy.requests)
        self.assertNoCred(runs)

    def test_X_16_connect_any_3xx(self):
        """Every 3xx answer to CONNECT is a redirect, not only 301/302/303/307/308: with
        300, 304, 305, 306 and 399 both gates block with an ERROR naming the status, and
        auto does not fall back to the claude CLI (which would answer PASS here)."""
        url = "https://%s/api/generate" % PROXY_HOST
        for code in (300, 304, 305, 306, 399):
            proxy = RedirectingServer(location="http://%s/x" % PROXY_HOST, code=code)
            self.addCleanup(proxy.close)
            env = {"https_proxy": proxy.url, "HTTPS_PROXY": proxy.url, "no_proxy": "",
                   "NO_PROXY": "", "VALIDATION_GATE_JUDGE": "auto", "FAKE_CLAUDE_MODE": "PASS",
                   "PATH": H.fake_claude_cli_dir(self.home) + ":/usr/bin:/bin"}
            main = self.run_main(H.PROSE, url, sid="x16n-%d-m" % code, ancestry="plain",
                                 env_extra=env)
            sub = self.run_sub(H.PROSE, url, sid="x16n-%d-s" % code, ancestry="plain",
                               env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
            for run, kind in ((main, "completion"), (sub, "subagent")):
                self.assertEqual(run.decision, "block", (code, kind))
                v = H.latest_verdict(self.home, kind)["verdict"]
                self.assertEqual(v["verdict"], "ERROR", (code, kind))
                self.assertRegex(v["reason"], r"HTTP %d\b.*\(a redirect, not followed\)" % code,
                                 (code, kind))
            self.assertTrue(all(r.startswith("CONNECT ") for r in proxy.requests),
                            proxy.requests)
        self.assertEqual(H.read_jsonl(self.home, "claude-calls.log") or [], [],
                         "the claude CLI judged the claim")

    def test_X_16_units(self):
        """_http_json and ollama_has_model with every redirect code (GET, which urllib's
        default opener follows for all of them): a JudgeError naming the redirect, and
        nothing reaches the other origin."""
        servers = {}
        for code in (301, 302, 303, 307, 308):
            servers[code] = self.redirect_pair(code)
        body = ("import json; out = {}\n"
                "for code, url in %r.items():\n"
                "    try:\n"
                "        g._http_json(url + '/api/tags', None, {'x-api-key': %r}, 5, method='GET')\n"
                "        r = 'no error'\n"
                "    except g.JudgeError as e:\n"
                "        r = e.reason\n"
                "    out[code] = [r, g.ollama_has_model(url + '/api/generate', 'm', 5)[1]]\n"
                "print(json.dumps(out))" % ({c: o.url for c, (o, _x) in servers.items()},
                                             REDIRECT_KEY))
        code = self.gate_code("completion_claim_gate", "exec(%r)" % body)
        rc, out, err, _ = H.run_process(H.gate_cmd(self.home, self.gov, code=code),
                                        H.gate_env(self.home, H.free_port_url()), self.home)
        self.assertEqual(rc, 0, err[-600:])
        got = json.loads(out.strip().splitlines()[-1])
        for c, (origin, other) in servers.items():
            for reason in got[str(c)]:
                self.assertIn("HTTP %d from" % c, reason, c)
                self.assertIn("(a redirect, not followed)", reason, c)
                self.assertNotIn("/elsewhere", reason, c)
            self.assertEqual(len(origin.requests), 2, c)
            self.assertEqual(other.requests, [], "HTTP %d was followed" % c)

    # --- X-11: an exception while resolving the judge is an ERROR verdict ----------------

    def test_X_11(self):
        boom = ("def boom(*a, **k):\n"
                "    raise RuntimeError('resolve failed for vu:%s@host')\n"
                "g.resolve_judge = boom\n"
                "g.main()" % CRED)
        url = H.free_port_url()
        main = self.run_main(H.PROSE, url, sid="x11-m",
                             code=self.gate_code("completion_claim_gate", "exec(%r)" % boom))
        self.assertEqual(main.decision, "block")
        self.assertIn("could not verify", main.out["reason"])
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["verdict"], "ERROR")
        sub_code = self.gate_code("subagent_completion_gate", "exec(%r)" % boom)
        closed = self.run_sub(H.PROSE, url, sid="x11-sc", code=sub_code,
                              env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
        self.assertEqual(closed.decision, "block")
        self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"])
        opened = self.run_sub(H.PROSE, url, sid="x11-so", code=sub_code)
        self.assertEqual(opened.decision, "pass")
        self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"], "ERROR")
        self.assertNoCred([("main", main), ("sub-closed", closed), ("sub-open", opened)])

    # --- X-12: huge timeouts are clamped, not an OverflowError ----------------------------

    def test_X_12(self):
        for value in ("1e10", "1e300", "99999999999"):
            srv = self.ollama("FAIL")
            run = self.run_main(H.PROSE, srv.url, sid="x12m-%s" % value,
                                env_extra={"OLLAMA_VERIFIER_TIMEOUT_S": value})
            self.assertJudgedBlock(run, srv)
            srv = self.ollama("FAIL")
            sub = self.run_sub(H.PROSE, srv.url, sid="x12s-%s" % value,
                               env_extra={"SUBAGENT_GATE_TIMEOUT_S": value})
            self.assertJudgedBlock(sub, srv)
            self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["timeout_s"],
                             3600.0, value)

    def test_X_12_constants(self):
        names = ("OLLAMA_VERIFIER_TIMEOUT_S", "GEMINI_VERIFIER_TIMEOUT_S",
                 "VALIDATION_GATE_CLAUDE_CLI_TIMEOUT_S", "VALIDATION_GATE_ANTHROPIC_TIMEOUT_S",
                 "VALIDATION_GATE_OPENAI_TIMEOUT_S", "SUBAGENT_GATE_TIMEOUT_S")
        env = H.gate_env(self.home, H.free_port_url(), **{n: "1e10" for n in names})
        for module, body in (
                ("completion_claim_gate",
                 "import json; print(json.dumps([g.OLLAMA_TIMEOUT_S, g.CLAUDE_CLI_TIMEOUT_S, "
                 "g.ANTHROPIC_TIMEOUT_S, g.OPENAI_TIMEOUT_S, "
                 "g._int_setting('GEMINI_VERIFIER_TIMEOUT_S', 45), g._int_setting('NONE_X', 7)]))"),
                ("subagent_completion_gate",
                 "import json; print(json.dumps([g.OLLAMA_TIMEOUT_S]))")):
            rc, out, err, _ = H.run_process(
                H.gate_cmd(self.home, self.gov, code=self.gate_code(module, body)), env, self.home)
            self.assertEqual(rc, 0, err[-600:])
            got = json.loads(out.strip().splitlines()[-1])
            want = [3600, 3600, 3600, 3600, 3600, 7] if module.startswith("completion") else [3600]
            self.assertEqual(got, want, module)


class SubagentGateAlone(H.GateTestCase):
    """X-10: the subagent gate without the main gate (its import-failure fallbacks)."""

    GOV_MAIN = False

    def test_X_10_creds(self):
        runs = []
        for name, url in cred_urls().items():
            closed = self.run_sub(H.PROSE, url, sid="x10-%s-c" % name,
                                  env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
            self.assertEqual(closed.decision, "block", name)
            self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
            opened = self.run_sub(H.PROSE, url, sid="x10-%s-o" % name)
            self.assertEqual(opened.decision, "pass", name)
            runs += [(name, closed), (name + "/open", opened)]
        for name, run in runs:
            self.assertEqual(run.rc, 0, name)
            self.assertNotIn(CRED, run.stdout + run.stderr, name)
            self.assertNotIn("Traceback", run.stderr, name)
        self.assertEqual(H.files_containing(self.home, CRED), [])

    def test_X_13_X_14_alone(self):
        """The fallback helpers: malformed URLs are an ERROR decision, ambiguous userinfo leaks
        nothing, with either judge setting."""
        urls = dict(malformed_urls())
        urls.update(("amb-" + k, v) for k, v in ambiguous_cred_urls().items())
        runs = []
        for judge in ("auto", "ollama"):
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge)
            for name, url in urls.items():
                closed = self.run_sub(H.PROSE, url, sid="x13a%s-%s-c" % (judge[0], name),
                                      env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
                self.assertEqual(closed.decision, "block", name)
                self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
                opened = self.run_sub(H.PROSE, url, sid="x13a%s-%s-o" % (judge[0], name),
                                      env_extra=env)
                self.assertEqual(opened.decision, "pass", name)
                runs += [(judge + "/" + name, closed), (judge + "/" + name + "/open", opened)]
        for name, run in runs:
            self.assertEqual(run.rc, 0, name)
            self.assertNotIn(CRED, run.stdout + run.stderr, name)
            self.assertNotIn("Traceback", run.stderr, name)
        self.assertEqual(H.files_containing(self.home, CRED), [])

    def test_X_14_compat_alone(self):
        """The fallback _redact_url judges the NFKC form too: compatibility delimiters leak
        nothing, fail closed and fail open (with a notifier), with either judge setting."""
        notifier = body_notifier(self.home)
        runs = []
        for judge in ("auto", "ollama"):
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge, VALIDATION_GATE_NOTIFY=notifier)
            for name, url in compat_cred_urls().items():
                closed = self.run_sub(H.PROSE, url, sid="x14a%s-%s-c" % (judge[0], name),
                                      env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
                self.assertEqual(closed.decision, "block", name)
                self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
                opened = self.run_sub(H.PROSE, url, sid="x14a%s-%s-o" % (judge[0], name),
                                      env_extra=env)
                self.assertEqual(opened.decision, "pass", name)
                runs += [(judge + "/" + name, closed), (judge + "/" + name + "/open", opened)]
        for name, run in runs:
            self.assertEqual(run.rc, 0, name)
            self.assertNotIn(CRED, run.stdout + run.stderr, name)
            self.assertNotIn("Traceback", run.stderr, name)
        self.assertEqual(H.files_containing(self.home, CRED), [])

    def test_X_15_alone(self):
        """The fallback helpers refuse a URL with userinfo too (a percent-encoded '@'
        included): nothing reaches the proxy listener, fail closed and fail open (with a
        notifier), with either judge setting. Control: a URL without userinfo does."""
        proxy = RecordingProxy()
        self.addCleanup(proxy.close)
        notifier = body_notifier(self.home)
        ctrl = self.run_sub(H.PROSE, "http://%s/api/generate" % PROXY_HOST, sid="x15a-ctrl",
                            env_extra=dict(NO_CLI, SUBAGENT_GATE_FAIL_CLOSED="1", **proxy.env()))
        self.assertEqual(ctrl.decision, "block")
        self.assertEqual([line.split(" ")[:2] for line in proxy.lines],
                         [["POST", "http://%s/api/generate" % PROXY_HOST]])
        del proxy.lines[:]
        runs = []
        for judge in ("auto", "ollama"):
            env = dict(NO_CLI, VALIDATION_GATE_JUDGE=judge, VALIDATION_GATE_NOTIFY=notifier,
                       **proxy.env())
            for name, url in proxy_cred_urls().items():
                closed = self.run_sub(H.PROSE, url, sid="x15a%s-%s-c" % (judge[0], name),
                                      env_extra=dict(env, SUBAGENT_GATE_FAIL_CLOSED="1"))
                self.assertEqual(closed.decision, "block", name)
                self.assertIn("SUBAGENT COMPLETION GATE could not verify", closed.out["reason"], name)
                self.assertIn("holds a user:password@ part", closed.out["reason"], name)
                self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"],
                                 "ERROR", name)
                opened = self.run_sub(H.PROSE, url, sid="x15a%s-%s-o" % (judge[0], name),
                                      env_extra=env)
                self.assertEqual(opened.decision, "pass", name)
                runs += [(judge + "/" + name, closed), (judge + "/" + name + "/open", opened)]
        self.assertEqual(proxy.lines, [], "a request reached the proxy")
        for name, run in runs:
            self.assertEqual(run.rc, 0, name)
            self.assertNotIn(CRED, run.stdout + run.stderr, name)
            self.assertNotIn("Traceback", run.stderr, name)
        self.assertEqual(H.files_containing(self.home, CRED), [])

    def test_X_16_alone(self):
        """The fallback opener follows no redirect either: the judge origin answers 302 to
        another 127.0.0.1 origin, nothing reaches that origin, and the verdict is an ERROR
        naming the redirect, with either judge setting."""
        other = RedirectingServer()
        self.addCleanup(other.close)
        origin = RedirectingServer(location=other.url + "/elsewhere")
        self.addCleanup(origin.close)
        for judge in ("auto", "ollama"):
            run = self.run_sub(H.PROSE, origin.url + "/api/generate", sid="x16a-%s" % judge,
                               env_extra=dict(NO_CLI, VALIDATION_GATE_JUDGE=judge,
                                              SUBAGENT_GATE_FAIL_CLOSED="1"))
            self.assertEqual(run.rc, 0, judge)
            self.assertEqual(run.decision, "block", judge)
            v = H.latest_verdict(self.home, "subagent")["verdict"]
            self.assertEqual(v["verdict"], "ERROR", judge)
            self.assertIn("(a redirect, not followed)", v["reason"], judge)
            self.assertNotIn("Traceback", run.stderr, judge)
        self.assertEqual(len(origin.requests), 2)
        self.assertEqual(other.requests, [], "a request followed the redirect")

    def test_X_16_alone_connect(self):
        """The fallback names a 3xx answer to CONNECT as a redirect too: ERROR, blocks at
        SUBAGENT_GATE_FAIL_CLOSED=1, with either judge setting."""
        proxy = RedirectingServer(location="http://%s/x" % PROXY_HOST)
        self.addCleanup(proxy.close)
        for judge in ("auto", "ollama"):
            run = self.run_sub(H.PROSE, "https://%s/api/generate" % PROXY_HOST,
                               sid="x16ac-%s" % judge,
                               env_extra=dict(NO_CLI, VALIDATION_GATE_JUDGE=judge,
                                              SUBAGENT_GATE_FAIL_CLOSED="1",
                                              https_proxy=proxy.url, HTTPS_PROXY=proxy.url,
                                              no_proxy="", NO_PROXY=""))
            self.assertEqual(run.rc, 0, judge)
            self.assertEqual(run.decision, "block", judge)
            v = H.latest_verdict(self.home, "subagent")["verdict"]
            self.assertEqual(v["verdict"], "ERROR", judge)
            self.assertIn("(a redirect, not followed)", v["reason"], judge)
        self.assertTrue(all(r.startswith("CONNECT ") for r in proxy.requests), proxy.requests)

    def test_X_16_alone_connect_any_3xx(self):
        """The fallback names every 3xx answer to CONNECT, with its status: 300, 304, 305,
        306 and 399 as well as the five redirect codes."""
        for code in (300, 304, 305, 306, 399):
            proxy = RedirectingServer(location="http://%s/x" % PROXY_HOST, code=code)
            self.addCleanup(proxy.close)
            run = self.run_sub(H.PROSE, "https://%s/api/generate" % PROXY_HOST,
                               sid="x16an-%d" % code,
                               env_extra=dict(NO_CLI, VALIDATION_GATE_JUDGE="ollama",
                                              SUBAGENT_GATE_FAIL_CLOSED="1",
                                              https_proxy=proxy.url, HTTPS_PROXY=proxy.url,
                                              no_proxy="", NO_PROXY=""))
            self.assertEqual(run.decision, "block", code)
            v = H.latest_verdict(self.home, "subagent")["verdict"]
            self.assertEqual(v["verdict"], "ERROR", code)
            self.assertIn("returned HTTP %d (a redirect, not followed)" % code, v["reason"], code)

    def test_X_10_parser(self):
        """The fallback parse_verdict_text refuses anything but PASS/FAIL (RV-05)."""
        odd = ({"verdict": "PASS\u200b"}, {"verdict": "P A S S"}, {"verdict": True},
               {"verdict": "N/A"}, {"reason": "no verdict"})
        for i, obj in enumerate(odd):
            srv = self.ollama("custom", response_text=json.dumps(obj))
            run = self.run_sub(H.PROSE, srv.url, sid="x10p-%d" % i,
                               env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"})
            self.assertEqual(srv.count, 1, obj)
            self.assertEqual(run.decision, "block", obj)
            self.assertEqual(H.latest_verdict(self.home, "subagent")["verdict"]["verdict"],
                             "ERROR", obj)
        srv = self.ollama("PASS")
        self.assertEqual(self.run_sub(H.PROSE, srv.url, sid="x10p-pass",
                                      env_extra={"SUBAGENT_GATE_FAIL_CLOSED": "1"}).decision,
                         "pass")


if __name__ == "__main__":
    unittest.main()
