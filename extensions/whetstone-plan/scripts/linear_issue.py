#!/usr/bin/env python3
"""Print a Linear issue as the scope skill gives an issue to a run: its URL, `# <title>`, a blank line and its
description, word for word. It is to Linear what `gh issue view` is to GitHub. Standard library only.

    linear_issue.py <KEY-N>     e.g. ABC-123, in either case

Run by the scope skill in the person's session, never by a step of a workflow. It sends one read to Linear's API,
https://api.linear.app/graphql: the identifier, with the person's own key from $LINEAR_API_KEY. Comments are not read:
the intent is scoped from the issue as it is stated. The skill prints it to a file, so that for this step the tool
gate sends the Decision API the command and not the issue's text, as with `gh issue view`.

Prints nothing on standard output unless it read the issue. Exits 1 when Linear has no such issue to show this key,
2 when it could not be asked, each with one line on standard error that names the next step.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

# Under `python3 -I` the script's own folder is not on the path; its sibling modules are.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import spec_folder  # noqa: E402

API = "https://api.linear.app/graphql"
KEY_ENV = "LINEAR_API_KEY"
QUERY = "query($id: String!) { issue(id: $id) { identifier url title description } }"
TIMEOUT = 30  # seconds
BY_HAND = ("or save the issue's URL, `# <title>`, a blank line and its description in a file, and have the session "
           "scope from that file")


class Stop(Exception):
    """Why the issue was not printed, in one line that names the next step, and the exit code."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _one_line(text: object) -> str:
    """Text from Linear's answer, fit for one line of a terminal."""
    return re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in str(text))).strip()[:200]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to wherever it points; the API answers at its own address."""

    def redirect_request(self, *_):
        return None


def ask(issue: str, key: str) -> tuple[int, bytes]:
    """Linear's answer: the HTTP status and the body."""
    request = urllib.request.Request(
        API, data=json.dumps({"query": QUERY, "variables": {"id": issue}}).encode(),
        headers={"Content-Type": "application/json", "Authorization": key})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:  # GraphQL errors come with a 4xx and say why in the body
        return exc.code, exc.read()


def read(issue: str, status: int, body: bytes) -> str:
    """The issue's text from Linear's answer. `issue` is the identifier as Linear writes it, `ABC-123`."""
    try:
        answer = json.loads(body)
        errors, data = answer.get("errors") or [], answer.get("data") or {}
        codes = {(e.get("extensions") or {}).get("code") for e in errors}
        said = "; ".join(_one_line(e.get("message")) for e in errors)
        found = data.get("issue")
    except (ValueError, AttributeError):
        raise Stop(2, f"Linear answered HTTP {status} with no JSON answer to the query. Next step: try again later, "
                      f"{BY_HAND}.") from None
    if status == 401 or "AUTHENTICATION_ERROR" in codes:
        raise Stop(2, f"Linear did not accept the key in {KEY_ENV} ({said or 'HTTP 401'}). Next step: set it to a "
                      "valid personal API key with read access.")
    if found is None and (not errors or re.search(r"not found", said, re.IGNORECASE)):
        raise Stop(1, f"Linear shows this key no issue {issue}. Next step: check the identifier, and that the key may "
                      "read its team.")
    if errors or found is None:
        raise Stop(2, f"Linear answered HTTP {status}: {said}. Next step: fix what it names, {BY_HAND}.")
    if not isinstance(found, dict) or not all(isinstance(found.get(k), str) and found[k].strip()
                                              for k in ("identifier", "url", "title")):
        raise Stop(2, f"Linear's answer for {issue} has no identifier, URL or title. Next step: try again later, "
                      f"{BY_HAND}.")
    if found["identifier"].upper() != issue:  # Linear still finds an issue moved to another team by its old identifier
        raise Stop(1, f"{issue} is now {_one_line(found['identifier'])} in Linear. Next step: scope it by that "
                      "identifier, so that its spec folder carries the one its branches will.")
    return f"{found['url']}\n# {found['title']}\n\n{found.get('description') or ''}"


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) != 1 or not spec_folder.LINEAR.fullmatch(args[0].lower()):
            raise Stop(2, "Usage: linear_issue.py <KEY-N>, a Linear issue's identifier, such as ABC-123. Next step: "
                          "give the identifier Linear shows.")
        key = os.environ.get(KEY_ENV, "").strip()
        if not key:
            raise Stop(2, f"{KEY_ENV} is not set. Next step: set it, in the shell Claude Code runs in, to a personal "
                          f"API key of yours with read access, {BY_HAND}.")
        issue = args[0].upper()
        try:
            status, body = ask(issue, key)
        except (OSError, http.client.HTTPException, ValueError) as exc:
            # ValueError: a key with a character no header may hold. Its message would quote the key.
            why = (f"{KEY_ENV} is not a key a request can carry" if isinstance(exc, ValueError) else
                   _one_line(str(exc) or type(exc).__name__))
            raise Stop(2, f"Linear could not be asked: {why}. Next step: fix what it names, {BY_HAND}.") from None
        text = read(issue, status, body)
    except Stop as stop:
        print(stop, file=sys.stderr)
        sys.exit(stop.code)
    sys.stdout.buffer.write((text.rstrip("\n") + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
