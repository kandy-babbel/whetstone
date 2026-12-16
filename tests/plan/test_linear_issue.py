"""linear_issue.py: what the scope skill reads a Linear issue with. Linear's answers are stood in for, by a server on
this machine where the request itself is tested; no test reaches the network."""
import contextlib
import http.client
import http.server
import io
import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from paths import PY, SCRIPTS

import linear_issue

ISSUE = {"identifier": "ABC-7", "url": "https://linear.test/acme/issue/ABC-7/demo", "title": "Demo",
         "previousIdentifiers": [], "description": "It fails.\n\n- `x` is “lost”\n"}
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
        for given, key in (("ABC-7", KEY), ("abc-7", f"{KEY}\n")):
            with self.subTest(given):
                code, out, err, calls = self.run_main(given, given=answer(ISSUE), key=key)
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
                                    "did not accept the key")
        self.assert_stopped(self.run_main("ABC-7", given=(401, b"<html>")), 2, "did not accept the key")

    def test_a_key_no_request_can_carry_is_refused_before_linear_is_asked(self):
        for key in (f"{KEY} x", f"{KEY}\nx", f"{KEY}\u00e9"):
            with self.subTest(key=key):
                result = self.run_main("ABC-7", given=answer(ISSUE), key=key)
                self.assert_stopped(result, 2, "a character no key has")
                self.assertEqual(result[3], [])

    def test_an_issue_linear_does_not_show_exits_1(self):
        for status in (200, 400):
            with self.subTest(status=status):
                given = answer(errors=[{"message": "Entity not found: Issue"}], status=status)
                self.assert_stopped(self.run_main("ABC-7", given=given), 1, "no issue ABC-7")

    def test_a_failure_is_never_told_as_an_issue_that_is_not_there(self):
        for status, body in ((503, b'{"message": "unavailable"}'), (500, b'{"data": null}'), (429, b"{}"),
                             (403, b'{"error": "blocked"}'), (302, b"{}"), (200, b'{"data": {"issue": null}}'),
                             (500, b'{"errors": [{"message": "upstream host not found"}]}')):
            with self.subTest(status=status, body=body):
                result = self.run_main("ABC-7", given=(status, body))
                self.assert_stopped(result, 2, f"HTTP {status}", "try again later")
                self.assertEqual("fix what it names" in result[2], b"upstream" in body)

    def test_a_reason_linear_gives_is_to_be_fixed(self):
        given = answer(errors=[{"message": "Invalid scope"}], status=403)
        self.assert_stopped(self.run_main("ABC-7", given=given), 2, "Invalid scope. Next step: fix what it names")

    def test_a_proxy_setting_that_cannot_be_read_is_named_and_not_quoted(self):
        for proxy in ("http:/me:hunter2@proxy.test", "http://me:hunter2", "http://proxy.test:hunter2"):
            with self.subTest(proxy):
                done = subprocess.run([*PY, str(SCRIPTS / "linear_issue.py"), "ABC-7"], capture_output=True, text=True,
                                      check=False, env={**os.environ, "LINEAR_API_KEY": KEY, "no_proxy": "",
                                                        "NO_PROXY": "", "https_proxy": proxy})
                self.assert_stopped((done.returncode, done.stdout, done.stderr), 2, "https_proxy")
                self.assertNotIn("hunter2", done.stderr)

    def moved(self, given, *folders, specs=(), before=("ABC-7",)):
        """A run on ABC-7, now XYZ-9, in a project with these spec folders; `specs` are those with a spec.md."""
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            for folder in (*folders, *specs):
                Path(folder).mkdir(parents=True)
            for folder in specs:
                Path(folder, "spec.md").write_text("# Intent\n")
            return self.run_main(given, given=answer({**ISSUE, "identifier": "XYZ-9",
                                                      "previousIdentifiers": list(before)}))

    def test_an_issue_that_moved_team_is_read_by_its_identifier_now(self):
        self.assert_stopped(self.moved("ABC-7"), 1, "ABC-7 is now XYZ-9 in Linear. Next step: give the issue as XYZ-9.")
        for specs in ((), ("specs/intent/xyz-9-demo",), ("specs/intent/abc-70-x", "specs/intent/7-demo")):
            with self.subTest(specs=specs):
                self.assertEqual(self.moved("XYZ-9", specs=specs)[0], 0)

    def test_a_spec_under_an_earlier_identifier_is_to_be_renamed_whichever_one_is_given(self):
        intent = "`specs/intent/abc-7-demo` to `specs/intent/xyz-9-demo`"
        rest = ("with `rescope specs/intent/xyz-9-demo XYZ-9`;", "the old ones' removal and the new FREEZE together")
        for given in ("ABC-7", "XYZ-9"):
            with self.subTest(given):
                self.assert_stopped(self.moved(given, specs=["specs/intent/abc-7-demo"]), 1, f"rename {intent};", *rest)
                self.assert_stopped(self.moved(given, "specs/design/abc-7-demo", specs=["specs/intent/abc-7-demo"]), 1,
                                    f"rename `specs/design/abc-7-demo` to `specs/design/xyz-9-demo`, {intent};", *rest)
                # The intent is renamed already, the design is not.
                self.assert_stopped(self.moved(given, "specs/design/abc-7-demo", specs=["specs/intent/xyz-9-demo"]), 1,
                                    "rename `specs/design/abc-7-demo` to `specs/design/xyz-9-demo`;", *rest)

    def test_folders_under_both_identifiers_are_never_renamed_onto_each_other(self):
        for new in ("specs/intent/xyz-9-demo", "specs/intent/xyz-9-other"):
            with self.subTest(new):
                result = self.moved("XYZ-9", specs=["specs/intent/abc-7-demo", new])
                self.assert_stopped(result, 1, "`specs/intent/abc-7-demo`", f"`{new}`", "keep one feature")
                self.assertNotIn("rename", result[2])

    def test_folders_under_two_earlier_identifiers_are_never_renamed_to_one(self):
        result = self.moved("XYZ-9", specs=["specs/intent/abc-7-demo", "specs/intent/def-3-demo"],
                            before=("ABC-7", "DEF-3"))
        self.assert_stopped(result, 1, "`specs/intent/abc-7-demo`, `specs/intent/def-3-demo`", "keep one feature")
        self.assertNotIn("rename", result[2])

    def test_folders_under_an_earlier_identifier_that_hold_no_spec_are_not_to_be_rescoped(self):
        for folder in ("specs/intent/abc-7-demo", "specs/design/abc-7-demo"):
            with self.subTest(folder):
                result = self.moved("XYZ-9", folder)
                self.assert_stopped(result, 1, f"`{folder}`", "None holds a spec", "scope the issue as XYZ-9")
                self.assertNotIn("rescope", result[2])

    def test_a_spec_in_the_design_tier_under_an_earlier_identifier_is_a_spec_all_the_same(self):
        """Renamed as any other: the rescope it names then says to move the spec.md to the intent tier."""
        result = self.moved("XYZ-9", "specs/intent/abc-7-demo", specs=["specs/design/abc-7-demo"])
        self.assert_stopped(result, 1, "`specs/design/abc-7-demo` to `specs/design/xyz-9-demo`",
                            "`rescope specs/intent/xyz-9-demo XYZ-9`")
        self.assertNotIn("None holds a spec", result[2])

    def test_any_other_answer_is_no_issue(self):
        limited = [{"message": "Rate limit\nexceeded\x1b[2J"}]
        for given, said in ((answer(errors=limited, status=400), "Rate limit exceeded"),
                            ((502, b"<html>"), "HTTP 502"), ((200, b"[]"), "HTTP 200"),
                            ((200, b'{"errors": ["x"]}'), "HTTP 200"), ((200, b'{"errors": 5}'), "HTTP 200"),
                            ((200, json.dumps({"data": {"issue": ISSUE}, "errors": limited}).encode()), "Rate limit"),
                            (answer("ABC-7"), "lacks"), (answer({**ISSUE, "title": " "}), "lacks"),
                            (answer({**ISSUE, "url": None}), "lacks"), (answer({**ISSUE, "identifier": "x"}), "lacks"),
                            (answer({k: v for k, v in ISSUE.items() if k != "previousIdentifiers"}), "lacks")):
            with self.subTest(given=given):
                result = self.run_main("ABC-7", given=given)
                self.assert_stopped(result, 2, said)
                self.assertNotIn("\x1b", result[2])

    def test_a_request_that_fails_says_why(self):
        for raises, said in ((urllib.error.URLError("no route"), "no route"), (TimeoutError(), "TimeoutError"),
                             (http.client.IncompleteRead(b""), "IncompleteRead")):
            with self.subTest(raises=raises):
                self.assert_stopped(self.run_main("ABC-7", raises=raises), 2, said)

    def test_the_script_runs_as_the_skill_runs_it(self):
        done = subprocess.run([*PY, str(SCRIPTS / "linear_issue.py"), "7"], capture_output=True, text=True, check=False)
        self.assert_stopped((done.returncode, done.stdout, done.stderr), 2, "Usage: linear_issue.py")


class Ask(unittest.TestCase):
    """The one request, against a server on this machine in Linear's place."""

    def asked(self, status, body=b"{}", **headers):
        """(what ask returned, the requests the server got) when the server answers so."""
        got = []

        class Linear(http.server.BaseHTTPRequestHandler):
            def answer(self):
                got.append((self.command, self.headers, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
                self.send_response(status)
                for name, value in {**headers, "Content-Length": str(len(body))}.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = answer

            def log_message(self, *_):
                pass

        with http.server.HTTPServer(("127.0.0.1", 0), Linear) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with mock.patch.object(linear_issue, "API", f"http://127.0.0.1:{server.server_port}/graphql"), \
                        mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}):
                    return linear_issue.ask("ABC-7", KEY), got
            finally:
                server.shutdown()

    def test_it_posts_the_identifier_with_the_key_as_it_is_and_asks_for_what_is_printed(self):
        returned, [(method, headers, sent)] = self.asked(200, b'{"data": 1}')
        self.assertEqual(returned, (200, b'{"data": 1}'))
        self.assertEqual((method, headers["Authorization"], headers["Content-Type"]), ("POST", KEY, "application/json"))
        sent = json.loads(sent)
        self.assertEqual(sent["variables"], {"id": "ABC-7"})
        self.assertRegex(sent["query"], r"\{ identifier previousIdentifiers url title description \}")

    def test_a_server_that_never_answers_is_not_waited_for(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            api = f"http://127.0.0.1:{silent.getsockname()[1]}/graphql"
            closing = threading.Timer(10, silent.close)  # so that a request with no timeout fails instead of hanging
            closing.start()
            self.addCleanup(closing.cancel)
            with mock.patch.object(linear_issue, "API", api), mock.patch.object(linear_issue, "TIMEOUT", 0.2), \
                    mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}), self.assertRaises(TimeoutError):
                linear_issue.ask("ABC-7", KEY)

    def test_the_body_of_an_error_is_returned_with_its_status(self):
        self.assertEqual(self.asked(400, b'{"errors": []}')[0], (400, b'{"errors": []}'))

    def test_a_redirect_is_not_followed_with_the_key(self):
        for status in (301, 302, 303, 307, 308):
            for to in ("/else", "http://[bad/x"):
                with self.subTest(status=status, to=to):
                    returned, got = self.asked(status, Location=to)
                    self.assertEqual((returned[0], len(got)), (status, 1))


if __name__ == "__main__":
    unittest.main()
