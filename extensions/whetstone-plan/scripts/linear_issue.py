#!/usr/bin/env python3
"""Print a Linear issue as the scope skill gives an issue to a run: its URL, `# <title>`, a blank line and its
description, word for word. It is to Linear what `gh issue view` is to GitHub. Standard library only.

    linear_issue.py <KEY-N>     e.g. ABC-123, in either case

Run by the scope skill in the person's session, never by a step of a workflow. It sends one read to Linear's API,
https://api.linear.app/graphql: the identifier, with the person's own key from $LINEAR_API_KEY. Comments are not read:
the intent is scoped from the issue as it is stated. The skill prints it to a file, so that for this step the tool
gate sends the Decision API the command and not the issue's text, as with `gh issue view`.

Prints nothing on standard output unless it read the issue. Exits 1 when Linear has no such issue to show this key, or
when the issue moved between teams and is to be given, or its spec folders named, by its identifier now; and 2 when it
could not be asked or gave no usable answer. Each comes with one line on standard error that names the next step.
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
QUERY = "query($id: String!) { issue(id: $id) { identifier previousIdentifiers url title description } }"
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
    """A redirect would carry the key to wherever it points; the API answers at its own address. Each is left as the
    answer it is, its address not even read."""

    def http_error_302(self, *_):
        return None

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def ask(issue: str, key: str) -> tuple[int, bytes]:
    """Linear's answer: the HTTP status and the body."""
    request = urllib.request.Request(
        API, data=json.dumps({"query": QUERY, "variables": {"id": issue}}).encode(),
        headers={"Content-Type": "application/json", "Authorization": key})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.read()
    except urllib.error.HTTPError as exc:  # GraphQL errors come with a 4xx and say why in the body
        with exc:
            return exc.code, exc.read()


def moved(given: str, now: str, before: list[str], existing: dict[str, bool]) -> str | None:
    """Why an issue that moved between teams is not read yet, or None. Its identifier changed with its team, and its
    feature is named by the one it had: that spec would be missed, and the issue scoped a second time. `existing` is
    as spec_folder.problems takes it."""
    earlier = {issue.lower() for issue in (given, *before)} - {now.lower()}
    folders = {path: path.rsplit("/", 1) for path in sorted(existing)
               if path.startswith((f"{spec_folder.INTENT}/", f"{spec_folder.DESIGN}/"))}
    old = {path: f"{parent}/{now.lower()}{name.removeprefix(spec_folder.issue_of(name))}"
           for path, (parent, name) in folders.items() if spec_folder.issue_of(name) in earlier}
    if not old:
        return None if given == now else f"{given} is now {now} in Linear. Next step: give the issue as {now}."
    new = [path for path, (_, name) in folders.items() if spec_folder.issue_of(name) == now.lower()]
    has = (f"{now} had another identifier in Linear before, and has spec folders by it: "
           f"{', '.join(f'`{path}`' for path in old)}")
    after = [*old.values(), *new]
    features = {path.rsplit("/", 1)[1] for path in after}
    if len(features) > 1 or len(set(after)) < len(after):  # two features, or two folders that would become one
        return (f"{has}; and by this one: {', '.join(f'`{path}`' for path in new) or 'none'}. Next step: keep one "
                "feature for the issue, move the folders of the others away, then start again.")
    intent = f"{spec_folder.INTENT}/{features.pop()}"
    if not any(existing[path] for path in (*old, *new) if old.get(path, path) == intent):
        return f"{has}. None holds a spec. Next step: move them away, then scope the issue as {now}."
    return (f"{has}. Next step: rename {', '.join(f'`{a}` to `{b}`' for a, b in old.items())}; write {now} and the new "
            f"name where their files give the old ones; scope it again with `rescope {intent} {now}`; and commit the "
            "renamed folders, the old ones' removal and the new FREEZE together.")


def read(issue: str, status: int, body: bytes, existing: dict[str, bool]) -> str:
    """The issue's text from Linear's answer. `issue` is the identifier as Linear writes it, `ABC-123`."""
    refused = Stop(2, f"Linear did not accept the key in {KEY_ENV}. Next step: set it to a valid personal API key with "
                      "read access.")
    if status == 401:
        raise refused
    try:
        answer = json.loads(body)
        errors = [(_one_line(e.get("message")), (e.get("extensions") or {}).get("code"))
                  for e in answer.get("errors") or []]
        found = (answer.get("data") or {}).get("issue")
    except (ValueError, AttributeError, TypeError):  # no JSON, or not of GraphQL's form: no answer to the query
        errors, found = [], None
    if any(code == "AUTHENTICATION_ERROR" for _, code in errors):
        raise refused
    # Linear's schema has no empty issue, so only its own error says there is none; any other answer is a failure.
    if any(said.startswith("Entity not found") for said, _ in errors):
        raise Stop(1, f"Linear shows this key no issue {issue}. Next step: check the identifier, and that the key may "
                      "read its team.")
    if status != 200 or errors or found is None:
        why = "; ".join(said for said, _ in errors)
        if why:
            raise Stop(2, f"Linear answered HTTP {status}: {why}. Next step: fix what it names, or try again later, "
                          f"{BY_HAND}.")
        raise Stop(2, f"the answer was HTTP {status} with no issue and no reason, from Linear or from a proxy before "
                      f"it. Next step: try again later, or check the proxy if there is one, {BY_HAND}.")
    if (not isinstance(found, dict) or not all(isinstance(found.get(k), str) and found[k].strip()
                                               for k in ("identifier", "url", "title"))
            or not spec_folder.LINEAR.fullmatch(found["identifier"].lower())
            or not isinstance(found.get("previousIdentifiers"), list)):
        raise Stop(2, f"Linear's answer for {issue} lacks an identifier, its earlier ones, a URL or a title. Next "
                      f"step: try again later, {BY_HAND}.")
    stop = moved(issue, found["identifier"].upper(), [str(i) for i in found["previousIdentifiers"]], existing)
    if stop:
        raise Stop(1, stop)
    return f"{found['url']}\n# {found['title']}\n\n{found.get('description') or ''}"


def main() -> None:
    args = sys.argv[1:]
    try:
        if len(args) != 1 or not spec_folder.LINEAR.fullmatch(args[0].lower()):
            raise Stop(2, "Usage: linear_issue.py <KEY-N>, a Linear issue's identifier, such as ABC-123. Next step: "
                          "give the identifier Linear shows.")
        key = os.environ.get(KEY_ENV, "").strip()
        if not key:
            raise Stop(2, f"{KEY_ENV} is not set. Next step: set it, in the shell you start Claude Code from, to a "
                          f"personal API key of yours with read access, and start Claude Code again, {BY_HAND}.")
        if not re.fullmatch(r"[!-~]+", key):  # no header may hold it, and the request's own error would quote it
            raise Stop(2, f"{KEY_ENV} holds a space or a character no key has. Next step: set it to the key as Linear "
                          "gave it.")
        issue = args[0].upper()
        try:
            status, body = ask(issue, key)
        except (ValueError, http.client.InvalidURL):
            # A proxy setting urllib or http.client cannot read; the message may quote the proxy's password.
            raise Stop(2, "Linear could not be asked: the request could not be made. Next step: check the proxy "
                          f"settings in the environment, such as https_proxy, {BY_HAND}.") from None
        except (OSError, http.client.HTTPException) as exc:
            why = _one_line(str(exc) or type(exc).__name__)
            raise Stop(2, f"Linear could not be asked: {why}. Next step: fix what it names, {BY_HAND}.") from None
        text = read(issue, status, body, spec_folder._existing())
    except Stop as stop:
        print(stop, file=sys.stderr)
        sys.exit(stop.code)
    sys.stdout.buffer.write((text.rstrip("\n") + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
