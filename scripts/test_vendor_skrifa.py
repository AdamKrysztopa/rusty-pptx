"""Run the tests vendor/skrifa-freetype-2.14.3.patch adds to the vendored skrifa.

vendor/skrifa is outside the workspace and the upstream test modules of the crate need
font_test_data, which is not vendored, so `cargo test` on it does not compile. The patch's own test
modules need nothing of the kind: this copies the tree, drops every other `#[cfg(test)]` module and
the dev-dependencies, and runs the rest. The modules kept are the ones the patch adds, read from
the patch itself, and the run must pass exactly as many tests as the patch adds.

    test_vendor_skrifa.py            run them
    test_vendor_skrifa.py --list     print what the patch adds, per file
"""

from __future__ import annotations

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
VENDOR = REPO / "vendor" / "skrifa"
PATCH = REPO / "vendor" / "skrifa-freetype-2.14.3.patch"
CFG_TEST_MOD = re.compile(
    r"#\[cfg\(test\)\]\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)\s*([{;])"
)


def added(patch_text: str) -> tuple[dict[str, set[str]], dict[str, int]]:
    """The test modules and the `#[test]` count the patch adds, by file."""
    modules: dict[str, set[str]] = {}
    tests: dict[str, int] = {}
    current = None
    previous = ""
    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            current, previous = line.removeprefix("+++ b/"), ""
            continue
        if current is None or not line.startswith("+"):
            previous = ""
            continue
        text = line[1:]
        if re.match(r"\s*#\[test\]", text):
            tests[current] = tests.get(current, 0) + 1
        found = re.match(r"\s*mod\s+(\w+)\s*\{", text)
        if found and previous.strip() == "#[cfg(test)]":
            modules.setdefault(current, set()).add(found.group(1))
        previous = text
    return modules, tests


def skip_literal(src: str, i: int) -> int:
    """The index after the comment, string or char literal starting at `i`, or `i` itself."""
    if src.startswith("//", i):
        end = src.find("\n", i)
        return len(src) if end < 0 else end
    if src.startswith("/*", i):
        depth, i = 1, i + 2
        while depth and i < len(src):
            if src.startswith("/*", i):
                depth, i = depth + 1, i + 2
            elif src.startswith("*/", i):
                depth, i = depth - 1, i + 2
            else:
                i += 1
        return i
    raw = re.compile(r'b?r(#*)"').match(src, i)
    if raw:
        end = src.find('"' + raw.group(1), raw.end())
        return len(src) if end < 0 else end + 1 + len(raw.group(1))
    if src[i] == '"' or src.startswith('b"', i):
        i += 1 if src[i] == '"' else 2
        while i < len(src) and src[i] != '"':
            i += 2 if src[i] == "\\" else 1
        return i + 1
    char = re.compile(
        r"b?'(?:\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F]+\}|.)|[^\\'])'"
    ).match(src, i)
    return char.end() if char else i


def block_end(src: str, open_at: int) -> int:
    """The index after the brace that closes the one at `open_at`."""
    depth, i = 0, open_at
    while i < len(src):
        moved = skip_literal(src, i)
        if moved != i:
            i = moved
            continue
        if src[i] == "{":
            depth += 1
        elif src[i] == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise SystemExit("unbalanced braces")


def strip_test_modules(src: str, keep: set[str]) -> str:
    out, at = [], 0
    while True:
        found = CFG_TEST_MOD.search(src, at)
        if not found:
            out.append(src[at:])
            return "".join(out)
        out.append(src[at : found.start()])
        if found.group(1) in keep:
            out.append(src[found.start() : found.end()])
            at = found.end()
        elif found.group(2) == ";":
            at = found.end()
        else:
            at = block_end(src, found.end() - 1)


CFG_TEST_USE = re.compile(r"#\[cfg\(test\)\]\s*use\s[^;]*;[ \t]*\n?")
CFG_ATTR_TEST = re.compile(r"[ \t]*#\[cfg_attr\(test,[^\n]*\]\n")


def trim_manifest(text: str) -> str:
    sections = re.split(r"(?m)^(?=\[)", text)
    return "".join(
        s for s in sections if not re.match(r"\[(?:\[test\]\]|dev-dependencies)", s)
    )


def run(copy: pathlib.Path, expected: int) -> int:
    modules, _ = added(PATCH.read_text("utf-8"))
    for path in (copy / "src").rglob("*.rs"):
        rel = path.relative_to(copy).as_posix()
        text = path.read_text("utf-8")
        trimmed = strip_test_modules(text, modules.get(rel, set()))
        trimmed = CFG_ATTR_TEST.sub("", CFG_TEST_USE.sub("", trimmed))
        if trimmed != text:
            path.write_text(trimmed, "utf-8")
    manifest = copy / "Cargo.toml"
    manifest.write_text(trim_manifest(manifest.read_text("utf-8")), "utf-8")
    shutil.copy(REPO / "Cargo.lock", copy / "Cargo.lock")
    done = subprocess.run(
        ["cargo", "test", "--lib", "--manifest-path", str(manifest)],
        env={
            **{k: v for k, v in os.environ.items() if k != "CARGO_ENCODED_RUSTFLAGS"},
            "CARGO_TARGET_DIR": str(copy / "target"),
            "RUSTFLAGS": "--cap-lints allow",
        },
        capture_output=True,
        text=True,
        check=False,
    )
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    if done.returncode:
        return done.returncode
    results = re.findall(r"test result: ok\. (\d+) passed; 0 failed", done.stdout)
    if [int(n) for n in results] != [expected]:
        sys.stderr.write(
            f"expected {expected} passing tests, cargo reported {results}\n"
        )
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--vendor", type=pathlib.Path, default=VENDOR)
    args = parser.parse_args()
    modules, tests = added(PATCH.read_text("utf-8"))
    if args.list:
        for name in sorted(tests):
            print(name, tests[name], sorted(modules.get(name, ())))
        return 0
    stray = {f: n for f, n in tests.items() if f not in modules}
    if stray:
        sys.stderr.write(f"tests added outside a `#[cfg(test)] mod` block: {stray}\n")
        return 1
    with tempfile.TemporaryDirectory(prefix="skrifa-tests-") as tmp:
        copy = pathlib.Path(tmp) / "skrifa"
        shutil.copytree(args.vendor, copy)
        return run(copy, sum(tests.values()))


if __name__ == "__main__":
    sys.exit(main())
