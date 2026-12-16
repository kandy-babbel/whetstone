"""linear_issue.py: what the scope skill reads a Linear issue with. Linear's answers are stood in for; no test reaches
the network."""
import contextlib
import io
import json
import os
import unittest
import urllib.error
from unittest import mock

from paths import SCRIPTS  # noqa: F401  puts the scripts on the path

import linear_issue

ISSUE = {"identifier": "ABC-7", "url": "https://linear.test/acme/issue/ABC-7/demo", "title": "Demo",
         "description": "It fails.\n\n- `x` is “lost”\n"}
KEY = "lin_api_secret"


def answer(issue=None, errors=None, status=200):
    body = {"data": {"issue": issue}} if errors is None else {"errors": errors, "data": None}
    return status, json.dumps(body).encode()


class LinearIssue(unittest.TestCase):
    def run_main(self, *args, given=None, raises=None, key=KEY):
        """(exit code, stdout, stderr, the calls of ask) of one run."""
        out, err = io.TextIOWrapper(io.BytesIO(), encoding="utf-8"), io.StringIO()
        env = {k: v for k, v in os.environ.items() if k != linear_issue.KEY_ENV}
        if key is not None:
            env[linear_issue.KEY_ENV] = key
        code = 0
        with mock.patch.object(linear_issue, "ask", return_value=given, side_effect=raises) as ask, \
                mock.patch.dict(os.environ, env, clear=True), mock.patch("sys.argv", ["linear_issue.py", *args]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                linear_issue.main()
            except SystemExit as exc:
                code = exc.code
        return code, out.buffer.getvalue().decode("utf-8"), err.getvalue(), ask.call_args_list

    def assert_stopped(self, result, code, *said):
        self.assertEqual((result[0], result[1]), (code, ""), result)
        self.assertEqual(len(result[2].splitlines()), 1, result[2])
        self.assertNotIn(KEY, result[2])
        for phrase in (*said, "Next step:"):
            self.assertIn(phrase, result[2])

    def test_it_prints_the_issue_word_for_word_as_gh_issue_view_gives_one(self):
        for given in ("ABC-7", "abc-7"):
            with self.subTest(given):
                code, out, err, calls = self.run_main(given, given=answer(ISSUE))
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(out, f"{ISSUE['url']}\n# Demo\n\nIt fails.\n\n- `x` is “lost”\n")
                self.assertEqual(calls, [mock.call("ABC-7", KEY)])

    def test_an_issue_with_no_description_is_its_url_and_title(self):
        for description in (None, ""):
            with self.subTest(description=description):
                _, out, _, _ = self.run_main("ABC-7", given=answer({**ISSUE, "description": description}))
                self.assertEqual(out, f"{ISSUE['url']}\n# Demo\n")

    def test_anything_but_a_linear_identifier_is_refused_before_linear_is_asked(self):
        for args in ((), ("7",), ("#7",), ("ABC-07",), ("ABC",), ("ABC-7-demo",), ("ABC-7", "ABC-8"), ("ABC-7\n",)):
            with self.subTest(args=args):
                result = self.run_main(*args, given=answer(ISSUE))
                self.assert_stopped(result, 2, "Usage: linear_issue.py")
                self.assertEqual(result[3], [])

    def test_without_a_key_linear_is_not_asked_and_the_way_without_one_is_named(self):
        for key in (None, "", "  "):
            with self.subTest(key=key):
                result = self.run_main("ABC-7", given=answer(ISSUE), key=key)
                self.assert_stopped(result, 2, "LINEAR_API_KEY is not set", "in a file")
                self.assertEqual(result[3], [])

    def test_a_refused_key_is_named(self):
        errors = [{"message": "Authentication required", "extensions": {"code": "AUTHENTICATION_ERROR"}}]
        for status in (400, 401):
            with self.subTest(status=status):
                self.assert_stopped(self.run_main("ABC-7", given=answer(errors=errors, status=status)), 2,
                                    "did not accept the key", "Authentication required")

    def test_an_issue_linear_does_not_show_exits_1(self):
        for given in (answer(None), answer(errors=[{"message": "Entity not found: Issue"}])):
            with self.subTest(given=given):
                self.assert_stopped(self.run_main("ABC-7", given=given), 1, "no issue ABC-7")

    def test_an_issue_moved_to_another_team_names_its_identifier_now(self):
        self.assert_stopped(self.run_main("ABC-7", given=answer({**ISSUE, "identifier": "XYZ-9"})), 1,
                            "ABC-7 is now XYZ-9")

    def test_any_other_answer_is_no_issue(self):
        limited = [{"message": "Rate limit\nexceeded\x1b[2J"}]
        for given, said in ((answer(errors=limited, status=400), "Rate limit exceeded"),
                            ((502, b"<html>"), "HTTP 502"), ((200, b"[]"), "HTTP 200"),
                            ((200, b'{"errors": ["x"]}'), "HTTP 200"),
                            (answer("ABC-7"), "no identifier"), (answer({**ISSUE, "title": " "}), "no identifier")):
            with self.subTest(given=given):
                result = self.run_main("ABC-7", given=given)
                self.assert_stopped(result, 2, said)
                self.assertNotIn("\x1b", result[2])

    def test_a_request_that_fails_says_why_and_never_shows_the_key(self):
        for raises, said in ((urllib.error.URLError("no route"), "no route"), (TimeoutError(), "TimeoutError"),
                             (ValueError(f"Invalid header value b'{KEY}'"), "not a key a request can carry")):
            with self.subTest(raises=raises):
                self.assert_stopped(self.run_main("ABC-7", raises=raises), 2, said)

    def test_a_redirect_is_not_followed_with_the_key(self):
        self.assertIsNone(linear_issue._NoRedirect().redirect_request(None, None, 302, "", {}, "https://else.test/"))


if __name__ == "__main__":
    unittest.main()
