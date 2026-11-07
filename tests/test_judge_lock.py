"""L-*: the shared judge lock, end to end."""
import sys

sys.dont_write_bytecode = True

import os  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402

import _harness as H  # noqa: E402


def mode_of(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


class JudgeLock(H.GateTestCase):
    def lock_dir(self):
        return os.path.dirname(H.lock_path(self.home))

    def state_dir(self):
        d = os.path.join(self.home, ".claude", "state")
        os.makedirs(d, exist_ok=True)
        return d

    def parallel(self, *calls):
        results = [None] * len(calls)
        errors = []

        def runner(i, fn):
            try:
                results[i] = fn()
            except BaseException as e:  # noqa: BLE001 - surfaced below
                errors.append(e)

        threads = [threading.Thread(target=runner, args=(i, fn)) for i, fn in enumerate(calls)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(200)
        if errors:
            raise errors[0]
        return results

    def assertSerialized(self, srv):
        reqs = sorted(srv.requests, key=lambda r: r["t_start"])
        self.assertEqual(len(reqs), 2)
        self.assertGreaterEqual(reqs[1]["t_start"], reqs[0]["t_end"] - 0.05,
                                "the two judge calls overlapped")

    def test_L_01(self):
        srv = self.ollama("PASS")
        run = self.run_main(H.PROSE, srv.url, sid="l01")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(mode_of(self.lock_dir()), 0o700)
        self.assertEqual(mode_of(H.lock_path(self.home)), 0o600)
        self.assertEqual(os.path.getsize(H.lock_path(self.home)), 0)
        self.assertIs(srv.requests[0]["lock_busy"], True, "the lock was not held during the call")
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["lock"], "acquired")

    def test_L_02(self):
        srv = self.ollama("PASS", delay=3)
        a, b = self.parallel(lambda: self.run_main(H.PROSE, srv.url, sid="l02-aaaa"),
                             lambda: self.run_main(H.PROSE, srv.url, sid="l02-bbbb"))
        self.assertEqual((a.decision, b.decision), ("pass", "pass"))
        self.assertSerialized(srv)
        self.assertEqual(self.log().count("judge-lock: acquired after"), 1)

    def test_L_03(self):
        srv = self.ollama("PASS", delay=3)
        a, b = self.parallel(lambda: self.run_main(H.PROSE, srv.url, sid="l03-main"),
                             lambda: self.run_sub(H.PROSE, srv.url, sid="l03-sub"))
        self.assertEqual((a.decision, b.decision), ("pass", "pass"))
        self.assertSerialized(srv)

    def test_L_04(self):
        elsewhere = os.path.join(self.home, "elsewhere")
        os.mkdir(elsewhere)
        os.chmod(elsewhere, 0o755)
        self.state_dir()
        os.symlink(elsewhere, self.lock_dir())
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="l04")
        self.assertIn("judge-lock: untrusted (lock dir is a symlink or not a directory), "
                      "proceeding unserialized", self.log())
        self.assertJudgedBlock(run, srv)
        self.assertEqual(mode_of(elsewhere), 0o755)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_L_05(self):
        self.state_dir()
        os.mkdir(self.lock_dir())
        os.chmod(self.lock_dir(), 0o755)
        srv = self.ollama("PASS")
        run = self.run_main(H.PROSE, srv.url, sid="l05")
        self.assertEqual(run.decision, "pass")
        self.assertEqual(mode_of(self.lock_dir()), 0o700)
        self.assertNotIn("untrusted", self.log())
        self.assertEqual(H.latest_verdict(self.home, "completion")["verdict"]["lock"], "acquired")

    def _victim(self):
        victim = os.path.join(self.home, "victim.txt")
        with open(victim, "w") as fh:
            fh.write("keep-me")
        self.state_dir()
        os.mkdir(self.lock_dir(), 0o700)
        return victim

    def _read(self, path):
        with open(path) as fh:
            return fh.read()

    def test_L_06(self):
        victim = self._victim()
        os.symlink(victim, H.lock_path(self.home))
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="l06")
        self.assertIn("judge-lock: untrusted (lock file is a symlink), proceeding unserialized",
                      self.log())
        self.assertJudgedBlock(run, srv)
        self.assertEqual(self._read(victim), "keep-me")

    def test_L_07(self):
        victim = self._victim()
        os.link(victim, H.lock_path(self.home))
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="l07")
        self.assertIn("untrusted (lock file has 2 links)", self.log())
        self.assertJudgedBlock(run, srv)
        self.assertEqual(self._read(victim), "keep-me")

    def test_L_08(self):
        self.state_dir()
        os.mkdir(self.lock_dir(), 0o700)
        os.mkfifo(H.lock_path(self.home))
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="l08")
        self.assertIn("untrusted (lock file is not a regular file)", self.log())
        self.assertJudgedBlock(run, srv)
        self.assertLess(run.wall_s, 15)

    def test_L_09(self):
        srv = self.ollama("FAIL")
        run = self.run_main(H.PROSE, srv.url, sid="l09",
                            env_extra=self.notify_env(GEMINI_VERIFIER_CONFIRM="1", FAKE_AGY_MODE="FAIL"))
        self.assertEqual(run.decision, "block")
        agy = H.read_jsonl(self.home, "agy-calls.log")
        self.assertIsNotNone(agy, "agy was not called")
        self.assertEqual([r["lock"] for r in agy], ["free"])
        tg = H.read_jsonl(self.home, "notify.log")
        self.assertIsNotNone(tg, "the notifier was not called")
        self.assertEqual([r["lock"] for r in tg], ["free"])

    def test_L_10(self):
        """Two gates opening the lock at once in a fresh state dir both get it trusted.
        macOS openat(O_CREAT) can fail with a spurious ENOENT under that race (about 1 in 3
        opens without the retry), which left L-02's two gates unserialized."""
        code = self.gate_code("completion_claim_gate",
                              "fd, why = g._open_trusted_lock(); print(why or 'ok')")
        results = []
        for i in range(25):
            home = os.path.join(self.home, "race-%02d" % i)
            os.mkdir(home, 0o700)
            env = {"HOME": home, "PATH": "/usr/bin:/bin", "VALIDATION_GATE_JUDGE": "ollama"}
            procs = [subprocess.Popen([H.PY, "-s", "-B", "-c", code], env=env, cwd=home,
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for _ in range(2)]
            for p in procs:
                out, err = p.communicate(timeout=60)
                results.append(out.strip() or err.strip()[-200:])
        self.assertEqual([r for r in results if r != "ok"], [],
                         "a concurrent lock open was reported untrusted")


if __name__ == "__main__":
    unittest.main()
