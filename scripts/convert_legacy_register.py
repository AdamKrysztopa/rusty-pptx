#!/usr/bin/env python3
"""Turn a branch's older divergence register into contracts/divergences/DIV-nnn.toml files.

    # a docs/divergences.md register (task branches from before the TOML register)
    uv run python scripts/convert_legacy_register.py docs/divergences.md --only DIV-041,DIV-043 \\
        --field '*.input_class=supported' --field '*.owner_task=T22c' --field '*.approval=pending' \\
        --field '*.due=T22c' --field 'DIV-041.refs=[{kind="cargo", package="rusty-pptx-core", target="lib", path="image::tests::x"}]'

    # a contracts/divergences.toml register (task branches from the single-file register)
    uv run python scripts/convert_legacy_register.py contracts/divergences.toml

Run it on the task branch and commit the files before merging, so the merge check finds the
directory on both parents. Use --only for the entries the branch added: the others are
already on the target as files, and converting them again would only invite a merge conflict.

The markdown carries the prose (title, Behaviour, Scope, Test, Status), which is copied
verbatim. It does not carry input_class, owner_task, approval, due or the typed refs, so those
come from --field ID.KEY=VALUE (ID may be * for every selected entry; VALUE is a TOML value, or
bare text for a string). A missing field is an error, never a guess. A Status line that the
approval list does not render identically is kept verbatim as status_note.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import gen_divergences as gd

KEY_ORDER = (
    "id",
    "title",
    "input_class",
    "owner_task",
    "approval",
    "due",
    "pending_test",
    "delta",
    "scope",
    "test_note",
    "status_note",
    "refs",
)
LABELS = {
    "Behaviour": "behaviour",
    "Scope": "scope",
    "Test": "test",
    "Status": "status",
}
HEADING = re.compile(r"^## (DIV-\d{3}): (.+)$")
LABEL = re.compile(rf"^- ({'|'.join(LABELS)}): (.*)$")


class ConvertError(Exception):
    pass


def _string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _inline(table: dict) -> str:
    return "{ " + ", ".join(f"{k} = {_string(v)}" for k, v in table.items()) + " }"


def _value(key: str, value) -> str:
    if key in ("approval", "refs") and isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + "".join(f"  {_inline(item)},\n" for item in value) + "]"
    return _string(value)


def entry_text(entry: dict) -> str:
    """The TOML of one DIV file; it must parse back to exactly `entry`."""
    order = [k for k in KEY_ORDER if k in entry]
    text = "".join(f"{key} = {_value(key, entry[key])}\n" for key in order)
    if tomllib.loads(text) != entry:
        raise ConvertError(f"{entry.get('id')}: cannot be written as TOML unchanged")
    return text


def split_toml_register(text: str) -> list[dict]:
    """The `[[divergence]]` entries of a contracts/divergences.toml, as they are."""
    return tomllib.loads(text)["divergence"]


def markdown_sections(text: str) -> list[dict]:
    """Each `## DIV-nnn: title` entry with its Behaviour, Scope, Test and Status text."""
    sections: list[dict] = []
    for line in text.splitlines():
        heading = HEADING.match(line)
        if heading:
            sections.append({"id": heading[1], "title": heading[2]})
            continue
        label = LABEL.match(line)
        if label and sections:
            sections[-1][LABELS[label[1]]] = label[2]
    for section in sections:
        for key in ("behaviour", "scope", "test"):
            if key not in section:
                raise ConvertError(f"{section['id']}: the doc has no {key} line")
    return sections


TICKS = re.compile(r"`([^`]+)`")
JOINERS = re.compile(r"\band\b|[,.\s]")


def _source_tests(test: str) -> list[str]:
    """The test identifiers named in a Test line: its backticked items containing `::`."""
    return [t for t in TICKS.findall(test) if "::" in t]


def _ref_name(ref: dict) -> str:
    return (ref["node"] if ref["kind"] == "pytest" else ref["path"]).rsplit("::", 1)[-1]


def _map_every_test(ident: str, test: str, refs: list[dict]) -> None:
    """The refs map the Test line's identifiers one to one: none unmapped, none extra."""
    wanted = sorted(t.rsplit("::", 1)[-1] for t in _source_tests(test))
    given = sorted(_ref_name(r) for r in refs)
    if wanted != given:
        raise ConvertError(
            f"{ident}: refs must map exactly the test identifiers of its Test line "
            f"(unmapped: {sorted(set(wanted) - set(given)) or 'none'}, "
            f"extra: {sorted(set(given) - set(wanted)) or 'none'}): {test}"
        )


def _says_more_than_refs(test: str) -> bool:
    """True when the Test line has prose beyond its backticked identifiers and joiners."""
    return bool(JOINERS.sub("", TICKS.sub("", test)))


def entries_from_markdown(
    text: str, fields: dict[str, dict], only: list[str] | None = None
) -> list[dict]:
    """Entries of a markdown register; `fields[id]` and `fields["*"]` supply what it lacks."""
    sections = markdown_sections(text)
    chosen = [s for s in sections if only is None or s["id"] in only]
    unknown = sorted(set(only or []) - {s["id"] for s in sections})
    if unknown:
        raise ConvertError(f"the doc has no entry {', '.join(unknown)}")
    entries = []
    for section in chosen:
        ident = section["id"]
        given = {**fields.get("*", {}), **fields.get(ident, {})}
        pending_test = section["test"].startswith("pending (owner")
        need = ["input_class", "owner_task", "approval"] + (
            [] if pending_test else ["refs"]
        )
        absent = [k for k in need if k not in given]
        if absent:
            raise ConvertError(
                f"{ident}: not given on the command line: {', '.join(absent)}"
            )
        entry = {
            "id": ident,
            "title": section["title"],
            "input_class": given["input_class"],
            "owner_task": given["owner_task"],
            "approval": given["approval"],
            "delta": section["behaviour"],
            "scope": section["scope"],
            "refs": [] if pending_test else given["refs"],
        }
        if pending_test:
            entry["pending_test"] = section["test"]
        else:
            _map_every_test(ident, section["test"], entry["refs"])
            if _says_more_than_refs(section["test"]) or len(
                _source_tests(section["test"])
            ) != len(TICKS.findall(section["test"])):
                entry["test_note"] = section["test"]
        if given["approval"] == "pending" or pending_test:
            if "due" not in given:
                raise ConvertError(f"{ident}: not given on the command line: due")
            entry["due"] = given["due"]
        status = section.get("status")
        if status is not None and status != _rendered_status(entry):
            entry["status_note"] = status
        gd.validate_entry(entry)
        entries.append(entry)
    return entries


def _rendered_status(entry: dict) -> str | None:
    try:
        return gd.status_text(entry)
    except KeyError:
        return None


def write_entries(entries: list[dict], out: pathlib.Path) -> list[pathlib.Path]:
    """Write DIV-nnn.toml for each entry; an existing different file is an error."""
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for entry in entries:
        path = out / f"{entry['id']}.toml"
        text = entry_text(entry)
        if path.exists() and path.read_text("utf-8") != text:
            raise ConvertError(
                f"{path.name} exists with other content; resolve it by hand"
            )
        path.write_text(text, "utf-8")
        written.append(path)
    return written


def parse_field(text: str) -> tuple[str, str, object]:
    left, sep, raw = text.partition("=")
    ident, dot, key = left.partition(".")
    if not sep or not dot or not key or not (ident == "*" or gd.DIV_ID.match(ident)):
        raise ConvertError(
            f"--field needs ID.KEY=VALUE with ID like DIV-041 or *, got {text!r}"
        )
    try:
        value = tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        value = raw
    return ident, key, value


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    ap.add_argument(
        "source", type=pathlib.Path, help="docs/divergences.md or a .toml register"
    )
    ap.add_argument("--out", type=pathlib.Path, default=gd.REPO / gd.REGISTER_DIR)
    ap.add_argument("--only", help="comma-separated ids to convert (default: all)")
    ap.add_argument("--field", action="append", default=[], metavar="ID.KEY=VALUE")
    args = ap.parse_args(argv)
    try:
        text = args.source.read_text("utf-8")
        only = args.only.split(",") if args.only else None
        if args.source.suffix == ".toml":
            if args.field:
                raise ConvertError(
                    "a TOML register already has every field; drop --field"
                )
            entries = [
                e for e in split_toml_register(text) if only is None or e["id"] in only
            ]
        else:
            fields: dict[str, dict] = {}
            for item in args.field:
                ident, key, value = parse_field(item)
                fields.setdefault(ident, {})[key] = value
            entries = entries_from_markdown(text, fields, only)
        paths = write_entries(entries, args.out)
    except (ConvertError, gd.RegisterError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"wrote {len(paths)} divergence files to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
