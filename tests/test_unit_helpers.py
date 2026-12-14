"""U-*: in-process unit tests of the new main-gate helpers.

setUpModule points HOME at a temp realpath BEFORE the first import of the gate
(from a temp gov dir), so import side effects (verdict dir, lock dir constant,
TRANSCRIPTS_ROOT) all live in that temp HOME.
"""
import sys

sys.dont_write_bytecode = True

import fcntl  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import shutil  # noqa: E402
import socket  # noqa: E402
import struct  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import unittest  # noqa: E402
import urllib.error  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest import mock  # noqa: E402

import _harness as H  # noqa: E402

g = None
HOME = None
_OLD_HOME = None


def setUpModule():
    global g, HOME, _OLD_HOME
    HOME = H.make_home()
    H.scrub_process_env()
    _OLD_HOME = os.environ.get("HOME")
    os.environ["HOME"] = HOME
    os.environ["OLLAMA_URL"] = H.free_port_url()
    os.environ["VALIDATION_GATE_JUDGE"] = "ollama"   # these are Ollama-path unit tests
    gov = H.build_gov_dir(HOME)
    sys.path.insert(0, gov)
    import completion_claim_gate as mod  # noqa: PLC0415
    if os.path.dirname(os.path.abspath(mod.__file__)) != gov:
        raise AssertionError("imported the wrong completion_claim_gate (not the temp gov copy)")
    if "11434" in mod.OLLAMA_URL or "localhost" in mod.OLLAMA_URL:
        raise AssertionError("H-01: the in-process gate points at the real Ollama")
    g = mod


def tearDownModule():
    if _OLD_HOME is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = _OLD_HOME
    os.environ.pop("OLLAMA_URL", None)
    os.environ.pop("VALIDATION_GATE_JUDGE", None)
    shutil.rmtree(HOME, True)


class UnitBase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="gates-unit-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def transcript(self, sid, kind="sdk-cli", **kw):
        return H.write_transcript(HOME, sid, kind, sub="-unit-%s" % self.id().rsplit(".", 1)[-1], **kw)

    def fresh_lock_dir(self):
        """Point the gate's LOCK_DIR at a fresh temp HOME for this test."""
        d = Path(self.tmp) / ".claude" / "state" / "judge-lock"
        d.parent.mkdir(parents=True)
        p = mock.patch.object(g, "LOCK_DIR", d)
        p.start()
        self.addCleanup(p.stop)
        return d


# --- strict shape and prose envelope -------------

class StrictShape(UnitBase):
    def test_U_01(self):
        obj, code = g._strict_json_payload(H.JSON_Q)
        self.assertIsInstance(obj, dict)
        self.assertIsNone(code)

    def test_U_02(self):
        obj, code = g._strict_json_payload(H.JSON_ARR)
        self.assertIsInstance(obj, list)
        self.assertIsNone(code)

    def test_U_03(self):
        self.assertEqual(g._strict_json_payload(H.JSON_STR), (None, "not-container-start"))

    def test_U_04(self):
        self.assertEqual(g._strict_json_payload("123"), (None, "not-container-start"))

    def test_U_05(self):
        for text in (H.JSON_NAN, '{"a": Infinity}', '{"a": -Infinity}'):
            self.assertEqual(g._strict_json_payload(text), (None, "non-finite-constant"))

    def test_U_06(self):
        self.assertEqual(g._strict_json_payload(H.JSON_DUP), (None, "duplicate-key"))

    def test_U_07(self):
        self.assertEqual(g._strict_json_payload(H.JSON_TRAIL), (None, "invalid-json"))

    def test_U_08(self):
        self.assertEqual(g._strict_json_payload(H.JSON_FENCE), (None, "not-container-start"))

    def test_U_09(self):
        self.assertEqual(g._strict_json_payload(H.JSON_BIG), (None, "too-large"))

    def test_U_10(self):
        obj, code = g._strict_json_payload("[" * 100000 + "]" * 100000)
        self.assertIsNone(obj)
        self.assertIn(code, ("recursion", "invalid-json"))

    def test_U_10b(self):
        """The nesting cap is explicit (interpreter-independent) and ignores brackets in strings."""
        limit = g.JSON_SKIP_MAX_DEPTH
        obj, code = g._strict_json_payload("[" * limit + "]" * limit)
        self.assertIsInstance(obj, list)
        self.assertIsNone(code)
        self.assertEqual(g._strict_json_payload("[" * (limit + 1) + "]" * (limit + 1)),
                         (None, "recursion"))
        text = '{"s": "%s", "t": "\\"[{"}' % ("[{" * (limit + 10))
        obj, code = g._strict_json_payload(text)
        self.assertIsInstance(obj, dict)
        self.assertIsNone(code)

    def test_U_11(self):
        self.assertEqual(g._prose_envelope_code({"status": "all fixed and verified"}),
                         "prose-envelope-object")

    def test_U_12(self):
        self.assertEqual(g._prose_envelope_code(
            {"status": "ok", "summary": "Deployed and verified", "n": 3}), "prose-envelope-object")

    def test_U_13(self):
        self.assertIsNone(g._prose_envelope_code({"a": "x", "b": "y", "c": "z", "d": "done"}))

    def test_U_14(self):
        self.assertIsNone(g._prose_envelope_code({"result": {"status": "done"}}))

    def test_U_15(self):
        self.assertIsNone(g._prose_envelope_code({"questions": ["Is it done?"]}))

    def test_U_16(self):
        self.assertEqual(g._prose_envelope_code(json.loads(H.ARR_ENV)), "prose-envelope-array")

    def test_U_17(self):
        self.assertIsNone(g._prose_envelope_code(["done", "x", "y", "z"]))

    def test_U_18(self):
        # a completion claim written as a KEY of a small object is an envelope too.
        self.assertEqual(g._prose_envelope_code({"I fixed and verified everything, all done": 1}),
                         "prose-envelope-object")
        self.assertEqual(g._prose_envelope_code({"done": True, "verified": True}),
                         "prose-envelope-object")

    def test_U_19(self):
        # The size rule is unchanged: keys count only in objects of <= 3 keys, and
        # non-claim keys of a small structural payload still do not make an envelope.
        self.assertIsNone(g._prose_envelope_code({"a": 1, "b": 2, "c": 3, "all done and verified": 4}))
        self.assertIsNone(g._prose_envelope_code(json.loads(H.JSON_Q)))


# --- timeout labels ----------------------------------------

class Labels(UnitBase):
    def c(self, exc, t=2):
        return g.classify_verifier_exception(exc, "m", "u", t)

    def test_U_20(self):
        self.assertEqual(self.c(socket.timeout("timed out")), "Ollama (m) timed out after 2s")

    def test_U_21(self):
        self.assertEqual(self.c(TimeoutError(), 49.5), "Ollama (m) timed out after 49.5s")

    def test_U_22(self):
        self.assertEqual(self.c(urllib.error.URLError(socket.timeout("timed out"))),
                         "Ollama (m) timed out after 2s")

    def test_U_23(self):
        self.assertEqual(self.c(urllib.error.URLError(TimeoutError())), "Ollama (m) timed out after 2s")

    def test_U_24(self):
        got = self.c(urllib.error.URLError(ConnectionRefusedError(61, "Connection refused")))
        self.assertTrue(got.startswith("Ollama unreachable at u: <urlopen error"), got)

    def test_U_25(self):
        exc = urllib.error.HTTPError("u", 500, "Internal Server Error", {}, None)
        self.assertEqual(self.c(exc), "Ollama at u returned HTTP 500")

    def test_U_26(self):
        got = self.c(json.JSONDecodeError("Expecting value", H.BODY_SENTINEL, 0))
        self.assertEqual(got, "Ollama parse error: Expecting value: line 1 column 1 (char 0)")
        self.assertNotIn("BODY-SENTINEL", got)

    def test_U_27(self):
        got = self.c(UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"))
        self.assertTrue(got.startswith("Ollama parse error: "), got)

    def test_U_28(self):
        self.assertEqual(self.c(AttributeError("x")), "Ollama call failed: AttributeError")
        self.assertEqual(self.c(ConnectionResetError()), "Ollama call failed: ConnectionResetError")

    def test_U_29(self):
        # A non-HTTP OLLAMA_URL never reaches urllib: an ERROR verdict, which blocks fail-closed.
        self.fresh_lock_dir()
        target = os.path.join(self.tmp, "local-file.json")
        with open(target, "w") as fh:
            fh.write('{"response": "{\\"verdict\\": \\"PASS\\"}"}')
        for url in ("file://" + target, "FILE://" + target, "ftp://127.0.0.1:9/x", "data:,{}"):
            with mock.patch.object(g, "OLLAMA_URL", url):
                with mock.patch.object(g, "judge_urlopen") as uo:
                    v = g.call_verifier("All fixed and verified.", "")
            self.assertEqual(v["verdict"], "ERROR", url)
            self.assertEqual(v["reason"], "Ollama URL refused: the scheme is not http or https", url)
            self.assertEqual(uo.call_count, 0, url)


    def test_U_29b(self):
        # A proxy's answer to CONNECT: only a 3xx is a redirect; any other status is an
        # ordinary failure (under auto it falls back, as documented).
        def tunnel(text):
            return g._tunnel_redirect(urllib.error.URLError(OSError(text)))
        self.assertEqual(tunnel("Tunnel connection failed: 302 Found"), 302)
        self.assertEqual(tunnel("Tunnel connection failed: 307 Temporary Redirect"), 307)
        # Every 3xx, not only the five codes urllib follows (300, 304, 305, 306, 399 too).
        for code in (300, 301, 303, 304, 305, 306, 308, 399):
            self.assertEqual(tunnel("Tunnel connection failed: %d Moved" % code), code, code)
        self.assertEqual(tunnel("Tunnel connection failed: 502 Bad Gateway"), 0)
        self.assertEqual(tunnel("Tunnel connection failed: 200 OK"), 0)
        self.assertEqual(tunnel("[Errno 61] Connection refused"), 0)

    def test_U_29c(self):
        # A direct answer from the judge origin: every 3xx is a redirect (300, 304, 305,
        # 306 and 399 too, not only the five codes urllib follows); 2xx, 4xx, 5xx are not.
        def answer(code):
            return g._is_redirect(urllib.error.HTTPError("http://127.0.0.1:9/x", code, "m",
                                                         None, None))
        for code in (300, 301, 302, 303, 304, 305, 306, 307, 308, 399):
            self.assertTrue(answer(code), code)
        for code in (200, 299, 400, 404, 502):
            self.assertFalse(answer(code), code)
        self.assertFalse(g._is_redirect(urllib.error.URLError("refused")))


# --- the deadline ----------------------------------------------------

class Deadline(UnitBase):
    def dl(self, now):
        return g._Deadline(0, clock=lambda: float(now))

    def test_U_30(self):
        d = self.dl(0)
        self.assertEqual(d.hard, 80)
        self.assertEqual(d.backstop_at, 77)
        self.assertEqual(d.remaining(), 77)

    def test_U_31(self):
        self.assertEqual(self.dl(0).clamp(g.LOCK_WAIT_MAIN_S, g.TAIL_RESERVE_S + g.LOCK_JUDGE_RESERVE_S),
                         20.0)

    def test_U_32(self):
        d = self.dl(40)
        self.assertEqual(d.clamp(g.LOCK_WAIT_MAIN_S, g.TAIL_RESERVE_S + g.LOCK_JUDGE_RESERVE_S), 0.0)
        self.assertEqual(d.clamp(60, 7), 30.0)

    def test_U_33(self):
        self.assertEqual(self.dl(66).clamp(60, 7), 4.0)
        self.assertLess(self.dl(66).clamp(60, 7), g.MIN_JUDGE_S)

    def test_U_34(self):
        self.fresh_lock_dir()
        srv = H.FakeOllama(self.tmp, "PASS")
        self.addCleanup(srv.close)
        with mock.patch.object(g, "OLLAMA_URL", srv.url):
            v = g.call_verifier("done", "", deadline=self.dl(66))
        self.assertEqual(v["verdict"], "ERROR")
        self.assertTrue(v["reason"].startswith("hook budget exhausted before the verifier call"),
                        v["reason"])
        self.assertEqual(srv.count, 0)

    def test_U_36(self):
        # the clamp note is logged once, after the judge lock is released, on the
        # success path and on the failure path (here: connection refused).
        d = self.fresh_lock_dir()
        srv = H.FakeOllama(self.tmp, "PASS")
        self.addCleanup(srv.close)
        for url, want in ((H.free_port_url(), "ERROR"), (srv.url, "PASS")):
            seen = []

            def rec(msg):
                fd = os.open(str(d / g.LOCK_NAME), os.O_RDONLY)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fd, fcntl.LOCK_UN)
                    seen.append((msg, "free"))
                except BlockingIOError:
                    seen.append((msg, "held"))
                finally:
                    os.close(fd)

            with mock.patch.object(g, "OLLAMA_URL", url), mock.patch.object(g, "log", rec):
                v = g.call_verifier("done", "", deadline=self.dl(40))
            self.assertEqual(v["verdict"], want, url)
            self.assertLess(v["timeout_s"], g.OLLAMA_TIMEOUT_S)
            clamps = [s for s in seen if s[0].startswith("hook budget: Ollama timeout clamped to ")]
            self.assertEqual(clamps, [("hook budget: Ollama timeout clamped to %ss" % g._fmt_s(v["timeout_s"]),
                                       "free")], seen)

    def test_U_35(self):
        self.assertEqual((g._fmt_s(50.0), g._fmt_s(49.5), g._fmt_s(2)), ("50", "49.5", "2"))


# --- process ancestry ----------------------------------------

def _raw_procargs(exec_path, argv, env=("HOME=/h",)):
    body = exec_path.encode() + b"\0\0\0" + b"".join(a.encode() + b"\0" for a in argv)
    body += b"".join(e.encode() + b"\0" for e in env)
    return struct.pack("=i", len(argv)) + body


class Ancestry(UnitBase):
    def test_U_40(self):
        ctypes, lib = g._libsystem()
        info = g._proc_bsdinfo(ctypes, lib, os.getpid())
        self.assertIsNotNone(info, "proc_pidinfo(PROC_PIDTBSDINFO) failed on this process")
        self.assertEqual(info[:2], (os.getppid(), os.geteuid()))
        now_us = int(time.time() * 1000000)
        self.assertTrue(0 < info[2] <= now_us, "process start time is not in the past")

    def test_U_41(self):
        probe = (
            "import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); "
            "import os, completion_claim_gate as g; ct, lib = g._libsystem(); "
            "p = g._parse_procargs2(g._procargs2(ct, lib, os.getpid())); "
            "a0 = bool(p) and (p[1][0].endswith('python3') or p[1][0].endswith('Python')); "
            "mk = bool(p) and ('MARKER-ARG-41' in p[1]); "
            "print('argv0_ok=%s marker_in_argv=%s' % (a0, mk))"
        )
        gov = os.path.join(HOME, "gov")
        proc = subprocess.run([H.PY, "-I", "-c", probe, gov, "MARKER-ARG-41"],
                              capture_output=True, text=True, timeout=30,
                              env={"HOME": self.tmp, "PATH": "/usr/bin:/bin",
                                   "OLLAMA_URL": H.free_port_url()})
        self.assertEqual(proc.returncode, 0, "the KERN_PROCARGS2 probe child failed")
        self.assertEqual(proc.stdout.strip(), "argv0_ok=True marker_in_argv=True",
                         "KERN_PROCARGS2 did not return this process's own argv")

    def test_U_42(self):
        raw = struct.pack("=i", 2) + b"/x/claude\0\0\0claude\0-p\0HOME=/h\0"
        self.assertEqual(g._parse_procargs2(raw), ("/x/claude", ["claude", "-p"]))

    def test_U_43(self):
        cases = [
            struct.pack("=i", 0) + b"/x\0a\0",
            struct.pack("=i", 70000) + b"/x\0a\0",
            struct.pack("=i", 1) + b"/x/claude",
            b"abc",
            None,
        ]
        for raw in cases:
            self.assertIsNone(g._parse_procargs2(raw))

    def test_U_44(self):
        cases = [
            (["claude", "-p"], True),
            (["claude", "--print"], True),
            (["claude", "-pc"], False),
            (["claude", "--print=x"], False),
            (["claude", "fix -p"], False),
            (["-p"], False),
            (["claude", "--", "-p"], False),
            (["claude", "-p", "--", "x"], True),
        ]
        for argv, want in cases:
            self.assertEqual(g._argv_has_print_flag(argv), want, "print-flag case %d" % cases.index((argv, want)))

    def test_U_45(self):
        self.assertTrue(g._is_claude("/a/2.1.303", ["claude"]))
        self.assertTrue(g._is_claude("/a/claude", ["x"]))
        self.assertFalse(g._is_claude("/bin/bash", ["bash"]))

    def test_U_46(self):
        self.assertEqual(g._claude_ancestor_has_print_flag(0), (False, "ancestry-budget"))

    def _fake_walk(self, chain):
        """Patch the bsdinfo/procargs readers with a fake process table."""
        me, parent = os.getpid(), os.getppid()
        table = {me: chain[0], parent: chain[1]}

        def fake_info(ctypes, lib, pid):
            row = table.get(pid)
            return None if row is None else row[0]

        def fake_args(ctypes, lib, pid):
            row = table.get(pid)
            return None if row is None else row[1]

        p1 = mock.patch.object(g, "_proc_bsdinfo", fake_info)
        p2 = mock.patch.object(g, "_procargs2", fake_args)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def test_U_47(self):
        euid = os.geteuid()
        self._fake_walk([
            ((os.getppid(), euid, 1000), _raw_procargs("/usr/bin/python3", ["python3"])),
            ((1, euid, 2000), _raw_procargs("/x/claude", ["claude", "-p"])),
        ])
        self.assertEqual(g._claude_ancestor_has_print_flag(2.0), (False, "ancestry-start-order"))

    def test_U_48(self):
        euid = os.geteuid()
        self._fake_walk([
            ((os.getppid(), euid, 2000), _raw_procargs("/usr/bin/python3", ["python3"])),
            ((1, euid, 1000), _raw_procargs("/x/claude", ["claude", "--", "-p"])),
        ])
        self.assertEqual(g._claude_ancestor_has_print_flag(2.0),
                         (False, "claude-ancestor-without-print"))

    def test_U_49(self):
        # the parent's pid is recycled between its bsdinfo read and its argv read
        # (the second bsdinfo read shows a new start time) -> refused, so the claim is judged.
        euid = os.geteuid()
        me, parent = os.getpid(), os.getppid()
        args = {me: _raw_procargs("/usr/bin/python3", ["python3"]),
                parent: _raw_procargs("/x/claude", ["claude", "-p"])}
        reads = {"n": 0}

        def fake_info(ctypes, lib, pid):
            if pid == me:
                return (parent, euid, 2000)
            if pid == parent:
                reads["n"] += 1
                return (1, euid, 1000) if reads["n"] == 1 else (1, euid, 1500)
            return None

        with mock.patch.object(g, "_proc_bsdinfo", fake_info), \
                mock.patch.object(g, "_procargs2", lambda ctypes, lib, pid: args.get(pid)):
            self.assertEqual(g._claude_ancestor_has_print_flag(2.0), (False, "ancestry-pid-reused"))
        self.assertEqual(reads["n"], 2)
        reads["n"] = 0

        def stable_info(ctypes, lib, pid):
            return {me: (parent, euid, 2000), parent: (1, euid, 1000)}.get(pid)

        with mock.patch.object(g, "_proc_bsdinfo", stable_info), \
                mock.patch.object(g, "_procargs2", lambda ctypes, lib, pid: args.get(pid)):
            self.assertEqual(g._claude_ancestor_has_print_flag(2.0), (True, "ok"))


# --- transcript integrity -------------------------------------------

class Transcript(UnitBase):
    def scan(self, path, sid, budget=5.0):
        return g._scan_transcript_entrypoints(path, sid, budget)

    def test_U_50(self):
        self.assertEqual(self.scan(self.transcript("u50"), "u50"), (3, None))

    def test_U_51(self):
        want = {"cli": "entrypoint-not-sdk-cli", "mixed": "entrypoint-not-sdk-cli",
                "none": "entrypoint-none", "nonstring": "entrypoint-non-string"}
        for kind, code in want.items():
            sid = "u51-" + kind
            self.assertEqual(self.scan(self.transcript(sid, kind), sid), (0, code), kind)

    def test_U_52(self):
        self.assertEqual(self.scan(self.transcript("u52"), "u52-other"),
                         (0, "entrypoint-session-mismatch"))

    def test_U_53(self):
        self.assertEqual(self.scan(self.transcript("u53", bad_middle_line=True), "u53"),
                         (0, "transcript-bad-line"))

    def test_U_54(self):
        self.assertEqual(self.scan(self.transcript("u54", extra_lines=["[]"]), "u54"),
                         (0, "transcript-non-object-line"))

    def test_U_55(self):
        self.assertEqual(self.scan(self.transcript("u55", trailing_partial=True), "u55"), (3, None))

    def test_U_56(self):
        real = self.transcript("u56")
        link = os.path.join(os.path.dirname(real), "u56-link.jsonl")
        os.symlink(real, link)
        self.assertEqual(self.scan(link, "u56"), (0, "transcript-open-failed"))

    def test_U_57(self):
        real = self.transcript("u57")
        os.link(real, os.path.join(os.path.dirname(real), "u57-hard.jsonl"))
        self.assertEqual(self.scan(real, "u57"), (0, "transcript-nlink"))

    def test_U_58(self):
        d = os.path.join(HOME, "elsewhere")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "u58.jsonl")
        with open(p, "w") as fh:
            fh.write("\n".join(json.dumps(r) for r in H.transcript_records("u58")) + "\n")
        self.assertEqual(self.scan(p, "u58"), (0, "transcript-outside-root"))

    def test_U_59(self):
        self.assertEqual(self.scan("relative/x.jsonl", "u59"), (0, "transcript-path-relative"))
        self.assertEqual(self.scan("", "u59"), (0, "transcript-path-missing"))
        self.assertEqual(self.scan(None, "u59"), (0, "transcript-path-missing"))

    def test_U_60(self):
        p = os.path.join(H.projects_dir(HOME, "-unit-sparse"), "u60.jsonl")
        with open(p, "wb") as fh:
            fh.truncate(64 * 1024 * 1024 + 1)
        self.addCleanup(os.unlink, p)
        self.assertEqual(self.scan(p, "u60"), (0, "transcript-too-large"))

    def test_U_61(self):
        p = os.path.join(H.projects_dir(HOME, "-unit-missing"), "u61-absent.jsonl")
        self.assertEqual(self.scan(p, "u61"), (0, "transcript-open-failed"))

    def test_U_62(self):
        p = os.path.join(H.projects_dir(HOME, "-unit-fifo"), "u62.jsonl")
        os.mkfifo(p)
        self.addCleanup(os.unlink, p)
        t0 = time.monotonic()
        got = self.scan(p, "u62")
        self.assertLess(time.monotonic() - t0, 2.0)
        self.assertEqual(got, (0, "transcript-not-regular"))

    def test_U_63(self):
        self.assertEqual(self.scan(self.transcript("u63"), "u63", budget=0), (0, "transcript-budget"))

    def test_U_64(self):
        p = self.transcript("u64")
        self.assertEqual(self.scan(p, "unknown"), (0, "session-id-missing"))
        self.assertEqual(self.scan(p, ""), (0, "session-id-missing"))

    def test_U_65(self):
        p = self.transcript("u65")
        with mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            got = self.scan(p, "u65")
        self.assertEqual(got, (0, "transcript-uid-mismatch"))

    def test_U_66(self):
        p = os.path.join(H.projects_dir(HOME, "-unit-empty"), "u66.jsonl")
        open(p, "w").close()
        self.assertEqual(self.scan(p, "u66"), (0, "entrypoint-none"))


# --- the judge lock ---------------------------------------------

class Lock(UnitBase):
    def test_U_70(self):
        d = self.fresh_lock_dir()
        with g._judge_lock(1.0) as lk:
            self.assertEqual(lk.state, "acquired")
            self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(d / g.LOCK_NAME).st_mode & 0o777, 0o600)
            self.assertTrue(fcntl.fcntl(lk.fd, fcntl.F_GETFD) & fcntl.FD_CLOEXEC)

    def test_U_71(self):
        d = self.fresh_lock_dir()
        with g._judge_lock(1.0) as lk:
            fd = lk.fd
        self.assertEqual(os.stat(d / g.LOCK_NAME).st_size, 0)
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_U_72(self):
        self.fresh_lock_dir()
        with mock.patch("os.geteuid", return_value=os.geteuid() + 1):
            with g._judge_lock(1.0, lambda m: None) as lk:
                state, detail = lk.state, lk.detail
        self.assertEqual(state, "untrusted")
        self.assertTrue(detail.startswith("lock dir owned by uid"), detail)

    def test_U_73(self):
        d = self.fresh_lock_dir()
        d.mkdir(mode=0o700)
        other = os.stat(self.tmp)
        with mock.patch("os.lstat", return_value=other):
            with g._judge_lock(1.0, lambda m: None) as lk:
                state, detail = lk.state, lk.detail
        self.assertEqual(state, "untrusted")
        self.assertEqual(detail, "lock dir changed during open")

    def test_U_74(self):
        d = self.fresh_lock_dir()
        d.mkdir(mode=0o700)
        holder = os.open(str(d / g.LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        lines = []
        with g._judge_lock(0.5, lines.append) as lk:
            state, waited = lk.state, lk.waited_s
        self.assertEqual(state, "timeout")
        self.assertTrue(0.45 <= waited <= 1.2, "waited %.2fs" % waited)
        self.assertIn("judge-lock: wait 0.5s exceeded, proceeding unserialized", lines)

    def test_U_76(self):
        # the "acquired after" note is logged only after the lock is released.
        d = self.fresh_lock_dir()
        d.mkdir(mode=0o700)
        holder = os.open(str(d / g.LOCK_NAME), os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        seen = []

        def probe(msg):
            fd = os.open(str(d / g.LOCK_NAME), os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(fd, fcntl.LOCK_UN)
                seen.append((msg, "free"))
            except BlockingIOError:
                seen.append((msg, "held"))
            finally:
                os.close(fd)

        import threading  # noqa: PLC0415
        t = threading.Timer(1.2, fcntl.flock, (holder, fcntl.LOCK_UN))
        t.start()
        self.addCleanup(t.cancel)
        with g._judge_lock(5.0, probe) as lk:
            state = lk.state
            self.assertEqual(seen, [], "a lock note was logged while the lock was held")
        t.join()
        self.assertEqual(state, "acquired")
        self.assertEqual(len(seen), 1, seen)
        self.assertTrue(seen[0][0].startswith("judge-lock: acquired after "), seen)
        self.assertEqual(seen[0][1], "free")

    def test_U_75(self):
        d = self.fresh_lock_dir()
        with self.assertRaises(ValueError):
            with g._judge_lock(1, lambda m: None):
                raise ValueError("body failure")
        other = os.open(str(d / g.LOCK_NAME), os.O_RDONLY)
        self.addCleanup(os.close, other)
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(other, fcntl.LOCK_UN)


# --- the log: one call is one line ------------------------------

class LogOneLine(UnitBase):
    FORGED = "Verifier unavailable — failing CLOSED (session=forged-session)"

    def log_file(self):
        f = Path(self.tmp) / "completion_gate.log"
        f.touch(mode=0o600)
        p = mock.patch.object(g, "LOG_FILE", f)
        p.start()
        self.addCleanup(p.stop)
        return f

    def test_judge_reason_with_newline_is_one_line(self):
        # A judge reason that tries to forge a second, fail-closed log line for a session.
        f = self.log_file()
        reason = f"no evidence\n[2026-12-14T00:00:00+00:00] {self.FORGED}"
        with mock.patch.object(g, "_emit_event"), \
                mock.patch.object(g, "VERDICT_DIR", Path(self.tmp)):
            g._record_verdict({"verdict": "FAIL", "reason": reason}, "real-session", "done", None)
        lines = f.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^\[[^\]]*\] Verdict=FAIL — no evidence\\n\[2026-")
        # The forged text survives only inside the Verdict line, escaped.
        self.assertIn("no evidence\\n[2026-12-14T00:00:00+00:00] " + self.FORGED, lines[0])

    def test_every_line_break_is_escaped(self):
        breaks = "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"
        for writer in (g.log, g._log_nonblocking):
            with self.subTest(writer=writer.__name__):
                f = self.log_file()
                f.write_text("", encoding="utf-8")
                writer("a" + breaks + "b")
                text = f.read_text(encoding="utf-8")
                self.assertEqual(text.count("\n"), 1, repr(text))
                self.assertEqual(len(text.splitlines()), 1, repr(text))
                self.assertTrue(text.endswith(
                    "] a\\r\\n\\x0b\\x0c\\x1c\\x1d\\x1e\\x85\\u2028\\u2029b\n"), repr(text))


if __name__ == "__main__":
    unittest.main()
