"""The planner's config, read with the standard library: planner scripts run as `python3 -I -B`, without PyYAML.

`.specify/extensions/whetstone-plan/whetstone-plan-config.yml` lists the ADR folders as a YAML block list of plain
scalars, each relative to the code repository's root (`repo/` in a harness):

    adr_folders:
      - docs/adr

With no config, or no `adr_folders` key in it, the folders are `docs/adr`. A folder is letters, digits, `.`, `_` and
`-`, in segments joined by `/`; it lands in permission rules, which must not take a pattern or a parent folder from it.
"""
from __future__ import annotations

import re
from pathlib import Path

CONFIG = Path(".specify/extensions/whetstone-plan/whetstone-plan-config.yml")
DEFAULT_ADR_FOLDERS = ("docs/adr",)
_KEY = re.compile(r"adr_folders:\s*(?P<inline>[^#\s][^#]*?)?\s*(?:#.*)?")
_ITEM = re.compile(r"\s*-\s+(?P<folder>[^\s#'\"]+)\s*(?:#.*)?")
_SEGMENT = re.compile(r"[A-Za-z0-9._-]+")


def _folder(text: str, where: str) -> str:
    folder = text.rstrip("/")
    segments = folder.split("/")
    if not all(_SEGMENT.fullmatch(s) and s not in (".", "..") for s in segments):
        raise ValueError(f"{where}: `{text}` is not a folder relative to the repository's root, written with "
                         "letters, digits, `.`, `_` and `-` in segments joined by `/`")
    return folder


def adr_folders(text: str | None) -> list[str]:
    """The ADR folders a config's text lists, sorted; the default for no config (None) or no key. Raises ValueError,
    naming the line, on anything else."""
    if text is None:
        return list(DEFAULT_ADR_FOLDERS)
    lines = text.splitlines()
    for n, line in enumerate(lines, 1):
        if not line.startswith("adr_folders:"):
            continue
        key = _KEY.fullmatch(line)
        if key is None or (key["inline"] or "[]") != "[]":
            raise ValueError(f"{CONFIG} line {n}: `adr_folders:` takes a block list, one `- <folder>` per line")
        if key["inline"]:
            return []
        found = set()
        for m, item in enumerate(lines[n:], n + 1):
            if not item.strip() or item.lstrip().startswith("#"):
                continue
            if not item.startswith((" ", "-")):
                break
            entry = _ITEM.fullmatch(item)
            if entry is None:
                raise ValueError(f"{CONFIG} line {m}: each ADR folder is a `- <folder>` line, a plain scalar")
            found.add(_folder(entry["folder"], f"{CONFIG} line {m}"))
        if not found:
            raise ValueError(f"{CONFIG} line {n}: `adr_folders:` lists no folder; write `adr_folders: []` for none")
        return sorted(found)
    return list(DEFAULT_ADR_FOLDERS)


def read_adr_folders() -> list[str]:
    """The project's ADR folders. Raises OSError or ValueError when the config cannot be read."""
    return adr_folders(CONFIG.read_text(encoding="utf-8") if CONFIG.is_file() else None)
