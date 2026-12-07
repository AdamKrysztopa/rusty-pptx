"""Run by the pinned python-pptx in an isolated child: its own no-edit save of a deck, its save of
the reference fill, and what that fill reported and changed. Usage:
oracle_fill.py <repo> <deck.pptx> <spec.json> <out dir>."""

from __future__ import annotations

import json
import sys


def main(repo: str, src: str, spec: str, out: str) -> None:
    sys.path.insert(0, repo)
    from pptx import Presentation

    from tests.fast.oracle_tree import changes, renames, snapshot
    from tests.fast.template_reference import fill_template

    with open(spec, encoding="utf-8") as handle:
        spec_ = json.load(handle)
    Presentation(src).save(f"{out}/control.pptx")
    prs = Presentation(src)
    before = snapshot(prs)
    try:
        report = fill_template(prs, spec_["data"], missing=spec_["missing"])
    except (KeyError, TypeError) as exc:
        kind = "KeyError" if isinstance(exc, KeyError) else "TypeError"
        result = {"error": [kind, str(exc.args[0])]}
    else:
        after = snapshot(prs)
        result = {
            "report": report,
            "changed": changes(before, after),
            "renamed": renames(before, after),
        }
        prs.save(f"{out}/filled.pptx")
    with open(f"{out}/result.json", "w", encoding="utf-8") as handle:
        json.dump(result, handle)


if __name__ == "__main__":
    main(*sys.argv[1:5])
