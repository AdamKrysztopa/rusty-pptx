"""A source scan for Python code or Python-object drops reached while a lock guard is alive.

It reads the Rust sources of the Python binding line by line, tracks which guards are alive (a named
`let g = x.lock();` until its block closes or `drop(g)`; a temporary guard in the head of a `match`/`if let`/
`while let` for the block it opens; the closure of a `Handle` read/write for its body) and reports
what runs inside them that can reach `__del__`, `__eq__`, `__lt__` or any other dunder:

- the comparison, sort, dedup, truncate, retain, clear, drain and `mem::take` of a container (of
  Python objects, or any container the scan cannot tell apart from one) and `drop(..)` of anything
  but a guard;
- a call on a Python object (`eq`, `lt`, `getattr`, `call*`, `hash`, `is_truthy`, `str`, `get_item`...);
- assignment through a guard (`*x.lock() = v` drops the old value inside it).

An intentional exception is listed in `ALLOWED` with the reason; everything else fails."""

from __future__ import annotations

import re

BANNED = re.compile(
    r"\.(?:sort\w*|dedup\w*|truncate|retain\w*|clear|drain|split_off|resize|swap_remove)\("
    r"|\bmem::take\("
    r"|\.(?:eq|ne|lt|le|gt|ge|rich_compare|getattr|call|call0|call1|call_method|call_method0|call_method1"
    r"|hash|is_truthy|str|repr|get_item|set_item|contains|is_instance|extract)\b"
    r"(?:::<[^>]*>)?\("
)
DROP = re.compile(r"\bdrop\((?!\s*(\w+)\s*\))")
ASSIGN = re.compile(r"\*[\w.()&\[\]]*\.(?:lock|try_lock)\(\)\s*=[^=]")
NAMED = re.compile(
    r"^\s*let\s+(?:mut\s+)?(\w+)\s*(?::[^=]+)?=\s*[^;]*\.(?:lock|try_lock)\(\)\s*;\s*$"
)
TEMP_HEAD = re.compile(
    r"^\s*(?:match|if let|while let|if|for)\b.*\.(?:lock|try_lock)\(\).*\{\s*$"
)
CLOSURE = re.compile(
    r"\.(?:read|write|read_detached|write_pair)\(.*\|[^|]*\|\s*\{?\s*$|\bmove\s*\|[^|]*\|\s*\{\s*$"
)

UNHELD = (
    "assignment through a lock guard",
    "operation on the same statement as a temporary guard",
)
# `PyVisit::call` reports a reference to the collector; it never runs Python.
VISITOR = re.compile(r"\bvisit\.call\(")

ALLOWED: dict[tuple[str, str], str] = {
    (
        "element.rs",
        "Some(i) if (lo..hi).contains(&(i as isize)) => Ok(i),",
    ): "a `Range` of integers",
    (
        "pkg_hooks.rs",
        "Python::attach(|py| callback.call0(py).map(drop))",
    ): "the test hook that breaks the rule on purpose, so the harness can see it caught",
}


def _check(line: str, guards: set[str]) -> list[str]:
    found = []
    if ASSIGN.search(line):
        found.append("assignment through a lock guard")
    if BANNED.search(line):
        found.append("container operation or Python call under a guard")
    for m in DROP.finditer(line):
        found.append("drop under a guard")
        break
    inline = re.search(r"\.(?:lock|try_lock)\(\)", line)
    if inline and (
        BANNED.search(line[inline.end() :])
        or re.search(r"\bdrop\(", line[: inline.start()])
    ):
        found.append("operation on the same statement as a temporary guard")
    for g in guards:
        if re.search(rf"\bdrop\(\s*{re.escape(g)}\s*\)", line):
            return [f for f in found if f != "drop under a guard"]
    return found


def scan(name: str, text: str) -> list[str]:
    """`file:line: reason: source` for each violation in the Rust source `text` of file `name`."""
    out: list[str] = []
    depth = 0
    live: list[
        tuple[str, bool, int]
    ] = []  # (guard name, named, depth it lives at or below)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.split("//", 1)[0].rstrip()
        stripped = line.strip()
        names = {g for g, named, _ in live if named}
        held = bool(live)
        for reason in _check(line, names):
            if not held and reason not in UNHELD:
                continue
            if (name, stripped) in ALLOWED or VISITOR.search(stripped):
                continue
            out.append(f"{name}:{number}: {reason}: {stripped}")
        for g in names:
            if re.search(rf"\bdrop\(\s*{re.escape(g)}\s*\)", line):
                live = [x for x in live if x[0] != g]
        opens, closes = line.count("{"), line.count("}")
        named_match = NAMED.match(line)
        if named_match:
            live.append((named_match.group(1), True, depth))
        elif TEMP_HEAD.match(line) or (CLOSURE.search(line) and line.endswith("{")):
            live.append(("", False, depth))
        depth += opens - closes
        live = [x for x in live if (depth >= x[2] if x[1] else depth > x[2])]
    return out
