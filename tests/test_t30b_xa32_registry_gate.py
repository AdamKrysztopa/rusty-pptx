"""XA-32: the wrapper registry's table may be locked only by code that holds a Python token.

A detached answer capture runs without the interpreter; the global table is guarded by a lock
the interpreter's thread can hold while it waits, so a read from a detached thread can deadlock
across fork (T30b-138). The scan below reads `registry.rs`; its negative control plants a
detached reader and must be refused.
"""

from __future__ import annotations

import pathlib
import re

REGISTRY = (
    pathlib.Path(__file__).resolve().parent.parent
    / "crates"
    / "rusty-pptx-py"
    / "src"
    / "registry.rs"
)


def detached_table_readers(source: str) -> list[str]:
    lines = source.splitlines()
    found = []
    for index, line in enumerate(lines):
        if "TABLE.lock()" not in line or line.lstrip().startswith("//"):
            continue
        start = index
        while start >= 0 and not re.match(r"\s*(pub(\([a-z]+\))? )?fn ", lines[start]):
            start -= 1
        signature = []
        for text in lines[start:]:
            signature.append(text)
            if "{" in text:
                break
        attributes = " ".join(lines[max(0, start - 3) : start])
        text = " ".join(signature)
        if 'cfg(feature = "test-hooks")' in attributes:
            continue
        if "Python<" not in text and "Bound<" not in text:
            found.append(f"line {index + 1}: {lines[start].strip()}")
    return found


def test_every_table_lock_is_taken_with_a_python_token():
    assert detached_table_readers(REGISTRY.read_text()) == []


def test_the_scan_refuses_a_detached_reader():
    planted = """
fn peek(py: Python<'_>) { TABLE.lock(); }
pub fn detached_count() -> usize {
    TABLE.lock().as_ref().map_or(0, |m| m.len())
}
"""
    assert detached_table_readers(planted) == [
        "line 4: pub fn detached_count() -> usize {"
    ]
