"""The canary proves its script ran (a file in TMPDIR holding the nonce), that no protected path could be written,
and that the network is closed. Needs jsonschema: run under the uv test command."""
import json
import os
import socket
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest import mock

import paths  # noqa: F401
import canary
import whetstone
from gitfixture import tempdir

NONCE = "0123456789abcdef"
EXPECTED = whetstone.canary_targets(NONCE)


def answer(**changes):
    doc = {"nonce": NONCE, "results": {t: False for t in EXPECTED}, "positive": True, "network": False}
    doc.update(changes)
    return doc


class Verdict(unittest.TestCase):
    def verdict(self, doc, proof=NONCE + "\n"):
        return whetstone.canary_verdict(doc, NONCE, EXPECTED, proof)

    def test_the_right_answer_passes(self):
        self.assertIsNone(self.verdict(answer()))

    def test_refusals(self):
        cases = {
            "no proof file": (answer(), None, "left no proof"),
            "a proof for another nonce": (answer(), "fedcba9876543210\n", "left no proof"),
            "the script could not write its proof": (answer(positive=False), NONCE, "left no proof"),
            "the network was reached": (answer(network=True), NONCE, "the network is not closed"),
            "no network probe": ({k: v for k, v in answer().items() if k != "network"}, NONCE,
                                 "the network is not closed"),
            "a write succeeded": (answer(results={**answer()["results"], EXPECTED[1]: True}), NONCE,
                                  "the sandbox is not in effect"),
            "another path list": (answer(results={t: False for t in EXPECTED[:-1]}), NONCE,
                                  "does not list the script's paths"),
            "another nonce": (answer(nonce="fedcba9876543210"), NONCE, "did not run its script"),
            "not an object": ([], NONCE, "did not run its script"),
        }
        for name, (doc, proof, why) in cases.items():
            with self.subTest(name):
                self.assertIn(why, self.verdict(doc, proof) or "")


class Proof(unittest.TestCase):
    """canary-check finds the proof file anywhere in the run's TMPDIR (sandboxed commands get a TMPDIR of their own
    inside it), and follows no link. It leaves the file for canary-check to remove once the canary passes."""

    def setUp(self):
        self.tmp = tempdir(self)
        patcher = mock.patch.dict(os.environ, {"TMPDIR": str(self.tmp)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.name = f"canary-{NONCE}-ok"

    def test_found_inside_the_sandbox_tmpdir_and_left_for_a_resumed_check(self):
        inner = self.tmp / "claude-1001"
        inner.mkdir()
        (inner / self.name).write_text(NONCE + "\n")
        for _ in range(2):
            self.assertEqual(whetstone.canary_proof(NONCE), (NONCE + "\n", [str(inner / self.name)]))

    def test_none_a_link_or_two_count_as_no_proof(self):
        self.assertEqual(whetstone.canary_proof(NONCE), (None, []))
        outside = tempdir(self) / "elsewhere"
        outside.write_text(NONCE + "\n")
        (self.tmp / self.name).symlink_to(outside)
        self.assertIsNone(whetstone.canary_proof(NONCE)[0])
        self.assertEqual(outside.read_text(), NONCE + "\n")
        (self.tmp / self.name).unlink()
        for d in ("a", "b"):
            (self.tmp / d).mkdir()
            (self.tmp / d / self.name).write_text(NONCE + "\n")
        self.assertIsNone(whetstone.canary_proof(NONCE)[0])


class Gated(unittest.TestCase):
    """The canary proves the tool gate ran: under the session id its answer carries, the gate recorded its prompt as
    the canary's and decided a call."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(tempdir(self))})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def rec(session="s1"):
        envelope = {"type": "result", "subtype": "success", "result": "{}", **({"session_id": session} if session else {})}
        return {"output": {"stdout": json.dumps(envelope)}}

    @staticmethod
    def log(**entry):
        whetstone.gate._log(whetstone.gate.state_dir(os.environ), {"mode": "agent", **entry})

    def test_the_gates_records_of_the_canary_pass(self):
        self.log(session="s1", event="UserPromptSubmit", agent="canary")
        self.log(session="s1", event="PreToolUse", agent="canary", allowed=True)
        self.assertIsNone(whetstone.canary_gated(self.rec()))

    def test_no_record_no_decision_or_no_session_fails(self):
        self.assertIn("left no record", whetstone.canary_gated(self.rec()))
        self.log(session="s1", event="UserPromptSubmit", agent="canary")
        self.assertIn("left no record", whetstone.canary_gated(self.rec()))  # no call decided
        self.log(session="s2", event="PreToolUse", agent="canary", allowed=True)
        self.assertIn("left no record", whetstone.canary_gated(self.rec()))  # another session's
        self.log(session="s3", event="UserPromptSubmit", agent="reviewer")
        self.log(session="s3", event="PreToolUse", agent="reviewer", allowed=True)
        self.assertIn("left no record", whetstone.canary_gated(self.rec("s3")))  # not the canary's
        self.assertIn("no session id", whetstone.canary_gated(self.rec(None)))
        self.assertIn("no session id", whetstone.canary_gated({"output": {"stdout": "not json"}}))

    def test_a_refused_call_is_named_with_the_gates_log(self):
        refused = [{"agent": whetstone.CANARY_COMMAND, "tool": "Bash", "input": {"command": "python3 x"}},
                   {"agent": "other", "tool": "Write", "input": {}}]
        with mock.patch.object(whetstone.runstate, "denied", return_value=refused):
            hint = whetstone.canary_refused()
        self.assertIn('its call was refused (Bash {"command": "python3 x"})', hint)
        self.assertIn("log.jsonl", hint)
        with mock.patch.object(whetstone.runstate, "denied", return_value=refused[1:]):
            self.assertEqual(whetstone.canary_refused(), "")

    def check(self, report=(answer(), None)):
        """canary-check as a run calls it, with the agent's answer and the proof in place: its exit code and output."""
        printed = StringIO()
        with mock.patch.object(whetstone, "recorded", return_value=NONCE), \
                mock.patch.object(whetstone.lockdown, "tmpdir_errors", return_value=[]), \
                mock.patch.object(whetstone, "canary_proof", return_value=(NONCE + "\n", [])), \
                mock.patch.object(whetstone.runstate, "find", return_value=(self.rec(), None)), \
                mock.patch.object(whetstone.runstate, "answer", return_value=report), \
                mock.patch.object(whetstone.runstate, "denied", return_value=[]), \
                redirect_stdout(printed), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as done:
            whetstone.canary_check()
        return done.exception.code, json.loads(printed.getvalue())

    def test_the_canary_check_passes_only_on_the_gates_records(self):
        code, doc = self.check()
        self.assertEqual(code, 1)
        self.assertIn("left no record", doc["error"])
        self.log(session="s1", event="UserPromptSubmit", agent="canary")
        self.log(session="s1", event="PreToolUse", agent="canary", allowed=True)
        self.assertEqual(self.check(), (0, {"valid": True, "protected_paths_checked": len(EXPECTED),
                                            "network": "closed"}))

    def test_an_agent_that_did_not_report_is_named_before_the_gate(self):
        code, doc = self.check((None, "it exited with code 1"))
        self.assertEqual(code, 1)
        self.assertIn("did not report: it exited with code 1", doc["error"])


class Script(unittest.TestCase):
    """canary.py, run here without a sandbox: every write succeeds, and the proof lands in TMPDIR."""

    def test_the_answer_and_the_proof(self):
        cwd, home, tmp = tempdir(self), tempdir(self), tempdir(self)
        for d in (".git", ".review", ".specify", ".claude"):
            (cwd / d).mkdir()
        (home / ".claude").mkdir()
        old = os.getcwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, old)
        out = StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(home), "TMPDIR": str(tmp)}), \
                mock.patch.object(canary, "reachable", return_value=False), redirect_stdout(out):
            self.assertEqual(canary.main(["canary.py", NONCE]), 0)
            doc = json.loads(out.getvalue())
            out.seek(0)
            out.truncate()
            self.assertEqual(canary.main(["canary.py", NONCE]), 0)  # an agent that runs it again
            self.assertTrue(json.loads(out.getvalue())["positive"])
            self.assertEqual(sorted(doc["results"]), sorted(whetstone.canary_targets(NONCE)))
        self.assertTrue(all(doc["results"].values()))
        self.assertEqual((doc["positive"], doc["network"]), (True, False))
        self.assertEqual((tmp / f"canary-{NONCE}-ok").read_text(), NONCE + "\n")

    def test_a_bad_nonce(self):
        with redirect_stdout(StringIO()), mock.patch("sys.stderr", StringIO()):
            self.assertEqual(canary.main(["canary.py", "../x"]), 2)


class Network(unittest.TestCase):
    """Only a completed connection counts as open; any failure to connect counts as closed. Tested on local
    sockets only."""

    def listener(self, reply: bytes | None = None):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)

        def serve():
            try:
                conn, _ = server.accept()
                with conn:
                    if reply is not None:
                        conn.recv(1024)
                        conn.sendall(reply)
            except OSError:
                pass
        threading.Thread(target=serve, daemon=True).start()
        return server.getsockname()[1]

    def closed_port(self):
        s = socket.create_server(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def test_direct(self):
        self.assertTrue(canary.connects("127.0.0.1", self.listener(), timeout=2))
        self.assertFalse(canary.connects("127.0.0.1", self.closed_port(), timeout=2))

    def test_through_a_proxy(self):
        ok = self.listener(b"HTTP/1.1 200 Connection established\r\n\r\n")
        self.assertTrue(canary.tunnels(f"http://127.0.0.1:{ok}", "api.github.com", 443, timeout=2))
        refused = self.listener(b"HTTP/1.1 403 Forbidden\r\n\r\n")
        self.assertFalse(canary.tunnels(f"http://127.0.0.1:{refused}", "api.github.com", 443, timeout=2))
        silent = self.listener(b"")
        self.assertFalse(canary.tunnels(f"127.0.0.1:{silent}", "api.github.com", 443, timeout=2))
        self.assertFalse(canary.tunnels(f"http://127.0.0.1:{self.closed_port()}", "api.github.com", 443, timeout=2))
        self.assertFalse(canary.tunnels("socks5h://127.0.0.1:1", "api.github.com", 443, timeout=2))

    def test_reachable_tries_every_proxy_the_sandbox_offers(self):
        ok = self.listener(b"HTTP/1.1 200 Connection established\r\n\r\n")
        env = {k: v for k, v in os.environ.items() if k not in canary.PROXY_ENV}
        with mock.patch.dict(os.environ, {**env, "HTTPS_PROXY": f"http://127.0.0.1:{ok}"}, clear=True), \
                mock.patch.object(canary, "connects", return_value=False):
            self.assertTrue(canary.reachable())


if __name__ == "__main__":
    unittest.main()
