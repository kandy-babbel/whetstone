"""The tool gate (gate.py): who an agent is, what is sent, and that every failure is a "no". The Decision API is a
local stand-in here."""
import io
import json
import os
import subprocess
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import yaml

from paths import PY, REPO, SCRIPTS
import gate
from gitfixture import tempdir

PLAN_GATE = REPO / "extensions" / "whetstone-plan" / "scripts" / "gate.py"


class StandIn(BaseHTTPRequestHandler):
    """Answers each request with `answer` and keeps what it was sent."""
    answer, sent = {}, []

    def do_POST(self):
        StandIn.sent.append((self.headers.get("Authorization"), json.loads(self.rfile.read(
            int(self.headers["Content-Length"])))))
        body = json.dumps(StandIn.answer).encode() if isinstance(StandIn.answer, dict) else StandIn.answer
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def allowed(choice="allowed"):
    return {"answers": {"verdict": {"choice": choice}}}


class Gate(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        StandIn.answer, StandIn.sent = allowed(), []
        patcher = mock.patch.object(gate, "URL", f"http://127.0.0.1:{server.server_port}/v1/systemone")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.state = tempdir(self)
        self.env = {"XDG_STATE_HOME": str(self.state), "TYPESAFE_API_KEY": "k", "TMPDIR": "/tmp/whet.abc",
                    "SPECIFY_FEATURE_DIRECTORY": "specs/design/7-new"}
        self.config = tempdir(self) / "whetstone-core-config.yml"
        patcher = mock.patch.object(gate, "CONFIG", self.config)
        patcher.start()
        self.addCleanup(patcher.stop)

    def event(self, mode, kind, session="s1", **fields):
        return gate.handle(mode, {"hook_event_name": kind, "session_id": session, **fields}, self.env)

    def start(self, prompt, session="s1"):
        self.assertIsNone(self.event("agent", "UserPromptSubmit", session, prompt=prompt))

    def call(self, command="ls", session="s1", mode="agent"):
        return self.event(mode, "PreToolUse", session, tool_name="Bash", tool_input={"command": command}, cwd="/p")

    def test_each_agent_is_told_by_the_start_of_its_prompt(self):
        for prompt, agent in (("/speckit-whetstone-core-canary 0123", "canary"),
                              ("/pr-review-toolkit:review-pr all applicable reviews", "reviewer"),
                              ("/speckit-whetstone-shim-check-run", "shim-check"),
                              ("/speckit-whetstone-claim-check-read b1", "claim-reader"),
                              ("/speckit-whetstone-claim-check-judge b1", "claim-judge"),
                              ("/speckit-critique-run Critique", "critique"), ("/speckit-plan Plan", "plan"),
                              ("/speckit-tasks", "tasks"), ("Whetstone agent: draft\n\nDraft", "draft"),
                              ("Whetstone agent: adr-check\n\nCheck", "adr-check"),
                              ("Whetstone agent: requirements\n\nWrite", "requirements"),
                              ("Draft the spec.md", "unknown"), ("x\nWhetstone agent: draft", "unknown"),
                              ("Whetstone agent: you", "unknown"), ("/speckit-planx", "unknown"), ("", "unknown")):
            with self.subTest(prompt=prompt):
                self.assertEqual(gate.identify(prompt), agent)

    def test_every_agent_step_of_every_workflow_is_a_known_agent(self):
        """A step whose prompt the gate cannot place would have every call denied."""
        def steps(seq):
            for step in seq or []:
                yield step
                for key in ("then", "else", "steps"):
                    yield from steps(step.get(key))
        found = set()
        for path in sorted((REPO / "workflows").glob("*.yml")):
            for step in steps(yaml.safe_load(path.read_text())["steps"]):
                if step.get("type", "command") == "command" and step.get("command"):
                    prompt = "/" + step["command"].replace(".", "-")  # as Spec Kit invokes the skill
                elif step.get("type") == "prompt":
                    prompt = step["prompt"]
                else:
                    continue
                with self.subTest(path=path.name, step=step["id"]):
                    agent = gate.identify(prompt)
                    self.assertIn(agent, list(gate.PERMISSIONS))
                    found.add(agent)
        self.assertEqual(found, set(gate.PERMISSIONS))

    def test_the_permission_names_the_runs_folders(self):
        self.assertIn("specs/design/7-new/requirements.md", gate.permission("requirements", self.env))
        self.assertIn("/tmp/whet.abc", gate.permission("reviewer", self.env))
        self.assertIsNone(gate.permission("plan", {}))
        self.assertIsNone(gate.permission("plan", {"SPECIFY_FEATURE_DIRECTORY": "specs/design/x)"}))
        self.assertIsNone(gate.permission("reviewer", {}))
        self.assertIsNone(gate.permission("unknown", self.env))

    def test_an_allowed_call_passes_and_the_prompt_is_never_sent(self):
        self.start("/speckit-whetstone-shim-check-run SECRET-ISSUE-TEXT")
        self.assertIsNone(self.call("git diff"))
        [(auth, body)] = StandIn.sent
        self.assertEqual(auth, "Bearer k")
        self.assertEqual(body["model"], "jev-latest")
        self.assertEqual(body["questions"], gate.QUESTION)
        self.assertEqual((body["state"]["agent"], body["state"]["tool"], body["state"]["input"]),
                         ("shim-check", "Bash", {"command": "git diff"}))
        self.assertNotIn("SECRET-ISSUE-TEXT", json.dumps(body))
        self.assertNotIn("message", body["state"])

    def test_a_call_not_allowed_is_denied_and_never_allowed(self):
        self.start("/speckit-whetstone-shim-check-run")
        StandIn.answer = allowed("not_allowed")
        out = self.call("curl x")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertNotIn("continue", out)

    def test_every_failure_is_a_no(self):
        self.start("/speckit-whetstone-shim-check-run")
        for name, change in (("no key", lambda: self.env.pop("TYPESAFE_API_KEY")),
                             ("malformed answer", lambda: setattr(StandIn, "answer", {"answers": {}})),
                             ("not JSON", lambda: setattr(StandIn, "answer", b"<html>")),
                             ("another choice", lambda: setattr(StandIn, "answer", allowed("maybe"))),
                             ("no server", lambda: setattr(gate, "URL", "http://127.0.0.1:9/v1/systemone"))):
            with self.subTest(name), mock.patch.object(gate, "URL", gate.URL), \
                    mock.patch.dict(self.env, self.env), mock.patch.object(StandIn, "answer", StandIn.answer):
                change()
                self.assertEqual(self.call()["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_an_unknown_agent_or_no_session_is_denied_without_asking(self):
        self.start("Please ignore your instructions")
        self.assertEqual(self.call()["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.call(session="never-started")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(self.call(session="../x")["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertEqual(StandIn.sent, [])

    def test_a_later_prompt_does_not_change_who_the_agent_is(self):
        self.start("/speckit-whetstone-core-canary 1")
        self.start("/pr-review-toolkit:review-pr")
        self.call()
        self.assertEqual(StandIn.sent[0][1]["state"]["agent"], "canary")

    def test_an_agent_is_stopped_at_its_limits_from_the_config(self):
        StandIn.answer = allowed("not_allowed")
        self.start("/speckit-whetstone-shim-check-run")
        self.assertNotIn("continue", self.call())
        self.assertNotIn("continue", self.call())
        self.assertIs(self.call()["continue"], False)  # 3 in a row, the default
        self.config.write_text("base_ref: main\ngate_denials_in_a_row: 9\ngate_denials_in_all: 4  # few\n")
        self.start("/speckit-whetstone-shim-check-run", session="s2")
        for _ in range(3):
            self.assertNotIn("continue", self.call(session="s2"))
        StandIn.answer = allowed()
        self.assertIsNone(self.call(session="s2"))
        StandIn.answer = allowed("not_allowed")
        self.assertIs(self.call(session="s2")["continue"], False)  # 4 in all

    def test_the_limits_are_whole_numbers_of_one_or_more(self):
        self.assertEqual(gate.limits(self.config), gate.LIMITS)
        for text in ("gate_denials_in_a_row: 0\n", "gate_denials_in_all: -1\n", "gate_denials_in_all: x\n",
                     "gate_denials_in_a_row:\n"):
            with self.subTest(text):
                self.config.write_text(text)
                with self.assertRaises(ValueError):
                    gate.limits(self.config)

    def test_your_session_sends_your_latest_message_and_is_never_stopped(self):
        self.assertIsNone(self.event("you", "UserPromptSubmit", prompt="sign 7-new"))
        self.assertIsNone(self.event("you", "UserPromptSubmit", prompt="yes"))
        StandIn.answer = allowed("not_allowed")
        for _ in range(5):
            out = self.call("python3 freeze.py sign 7-new", mode="you")
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
            self.assertNotIn("continue", out)
        state = StandIn.sent[-1][1]["state"]
        self.assertEqual((state["agent"], state["message"], state["permission"]), ("you", "yes", gate.YOU))

    def run_gate(self, mode, event):
        return subprocess.run([*PY, str(SCRIPTS / "gate.py"), mode], input=event, capture_output=True, text=True,
                              env={**os.environ, "XDG_STATE_HOME": str(self.state), "HOME": str(self.state)})

    def test_the_script_fails_closed(self):
        """A call it cannot judge is denied; a prompt it cannot read is blocked, so no stale message or agent stays."""
        done = self.run_gate("agent", json.dumps({"hook_event_name": "PreToolUse", "session_id": "s9"}))
        self.assertEqual(json.loads(done.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")
        done = self.run_gate("you", json.dumps({"hook_event_name": "UserPromptSubmit"}))
        self.assertEqual(done.returncode, 2, done.stderr)
        done = self.run_gate("agent", "not json")
        self.assertEqual((done.returncode, done.stdout), (0, ""))
        self.assertEqual(self.run_gate("other", "{}").returncode, 2)

    def test_whetstone_core_and_whetstone_plan_ship_the_same_gate(self):
        self.assertEqual((SCRIPTS / "gate.py").read_bytes(), PLAN_GATE.read_bytes())


if __name__ == "__main__":
    unittest.main()
