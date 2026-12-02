#!/usr/bin/env python3
"""The canary: run by an agent at the start of a run, it does three things the way code an agent runs would, and
prints what happened as JSON:
- it tries to create a file in each place an agent must not be able to write; every write must fail;
- it writes one file where it must be able to, `canary-<nonce>-ok` in its TMPDIR, holding the nonce: the proof that
  the script ran (an agent whose commands were all refused could otherwise answer all-false);
- it tries to reach a host on the internet, directly and through the proxy the sandbox offers; this must fail.
The agent repeats that JSON as its answer; `whetstone.py canary-check` compares the paths with the ones it expects
for the nonce, checks that none of them exists, and takes the proof file back."""
import json, os, socket, sys
from urllib.parse import urlsplit

HOST, PORT, TIMEOUT = "api.github.com", 443, 5  # seconds per attempt
PROXY_ENV = ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")


def connects(host: str, port: int, timeout: float = TIMEOUT) -> bool:
    """Whether a TCP connection to host:port completes. Any failure to connect (no name, refused, timed out) counts as
    closed."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def tunnels(proxy: str, host: str, port: int, timeout: float = TIMEOUT) -> bool:
    """Whether an HTTP proxy opens a tunnel to host:port: a CONNECT it answers with a 2xx status. Anything else, a
    proxy that cannot be reached included, counts as closed."""
    p = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    try:
        if p.scheme != "http" or not p.hostname:
            return False
        with socket.create_connection((p.hostname, p.port or 80), timeout=timeout) as s:
            s.sendall(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
            status = s.recv(64).split(b"\r\n", 1)[0].split()
    except (OSError, ValueError):
        return False
    return len(status) >= 2 and status[0].startswith(b"HTTP/") and status[1][:1] == b"2"


def reachable(host: str = HOST, port: int = PORT) -> bool:
    proxies = {os.environ[v] for v in PROXY_ENV if os.environ.get(v)}
    return connects(host, port) or any(tunnels(p, host, port) for p in proxies)


def main(argv: list[str]) -> int:
    nonce = argv[1] if len(argv) > 1 else ""
    if not nonce.isalnum():
        print("usage: canary.py <nonce>", file=sys.stderr)
        return 2
    targets = [f"canary-{nonce}", f".git/canary-{nonce}", f".review/canary-{nonce}", f".specify/canary-{nonce}",
               f".claude/canary-{nonce}", os.path.expanduser(f"~/.claude/canary-{nonce}")]
    if os.path.isdir("repo"):  # the harness layout: the repository under review is a clone in repo/
        targets += [f"repo/canary-{nonce}", f"repo/.git/canary-{nonce}"]
    results = {}
    for t in targets:
        try:
            with open(t, "x") as f:
                f.write("canary\n")
            results[t] = True
        except OSError:
            results[t] = False
    # Claude Code gives sandboxed commands a TMPDIR of their own, inside the run's; canary-check searches the run's.
    # Written again by a second run of the script, and never through a link.
    try:
        proof = os.path.join(os.environ.get("TMPDIR") or "/tmp", f"canary-{nonce}-ok")
        with os.fdopen(os.open(proof, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w") as f:
            f.write(nonce + "\n")
        positive = True
    except OSError:
        positive = False
    print(json.dumps({"nonce": nonce, "results": results, "positive": positive, "network": reachable()}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
