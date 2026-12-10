"""Agents' answers from Spec Kit's run state (runstate.py): taken only from an agent the tool gate recorded."""
import json
import os
import tempfile
import unittest
from unittest import mock

from paths import SCRIPTS  # noqa: F401
import gate
import runstate


def step(stdout, **output):
    return {"status": "completed", "outcome": "completed", "output": {"exit_code": 0, "stdout": stdout, **output}}


def envelope(session="s1", result='{"ok": true}', **fields):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": result,
                       "session_id": session, **fields})


class Answer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        # The gate's record of an agent, which it writes when the agent's prompt reaches its hook.
        gate._write(gate.state_dir(os.environ) / "sessions" / "agent-s1.json", {"agent": "shim-check"})

    def test_an_answer_from_an_agent_the_gate_recorded_is_taken(self):
        self.assertEqual(runstate.answer(step(envelope()), "x"), ({"ok": True}, None))

    def test_an_answer_from_an_agent_the_gate_never_saw_is_not(self):
        """Its hooks did not run (bare or safe mode, hooks turned off), so no one judged its calls."""
        for session in ("s2", None, "../s1"):
            with self.subTest(session=session):
                doc, why = runstate.answer(step(envelope(session)), "x")
                self.assertIsNone(doc)
                self.assertIn("the tool gate has no record of this agent", why)

    def test_a_gate_that_failed_at_the_prompt_is_named_with_its_error(self):
        """Claude Code answers a prompt its hook blocked with a success whose result is the hook's error."""
        blocked = ("UserPromptSubmit operation blocked by hook: [python3 -I -B " + "/x" * 120 + "/gate.py agent "
                   "UserPromptSubmit]: Whetstone's tool gate it failed: PermissionError: [Errno 13] Permission denied")
        doc, why = runstate.answer(step(envelope("s2", result=blocked)), "x")
        self.assertIsNone(doc)
        self.assertIn("or the gate failed at its prompt", why)
        self.assertIn("PermissionError: [Errno 13] Permission denied", why)

    def test_an_answer_that_is_not_claude_codes_json_result_is_not_taken(self):
        for stdout in ('{"ok": true}', "ok", json.dumps({"type": "other", "session_id": "s1"})):
            with self.subTest(stdout=stdout):
                doc, why = runstate.answer(step(stdout), "x")
                self.assertIsNone(doc)
                self.assertIn("not Claude Code's JSON result", why)


if __name__ == "__main__":
    unittest.main()
