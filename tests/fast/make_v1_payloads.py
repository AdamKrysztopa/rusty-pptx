"""Freezes what a build before FP17 wrote at schema version 1: `Deck.to_json()` and pickles of
the objects whose classes gained a field since.

Run it only with the wheel of commit d840dcb1 installed:

    python tests/fast/make_v1_payloads.py CHARTS.pptx EXPORTS.pptx OUT_DIR

EXPORTS.pptx is `make_export_deck.py`'s deck.
"""

from __future__ import annotations

import pathlib
import pickle
import sys

from rusty_pptx import fast


def main(charts: str, exports: str, out: str) -> None:
    assert not hasattr(fast.Slide, "hidden"), "this wheel is newer than d840dcb1"
    target = pathlib.Path(out)
    target.mkdir(parents=True, exist_ok=True)
    objects = {}
    for name, path in (("charts", charts), ("exports", exports)):
        deck = fast.parse(path)
        (target / f"{name}.json").write_bytes(deck.to_json())
        objects[name] = {
            "deck": deck,
            "slide_texts": fast.extract_text(path, notes=True),
            "chart_data": fast.chart_data(path),
        }
    (target / "objects.pickle").write_bytes(pickle.dumps(objects, protocol=4))


if __name__ == "__main__":
    main(*sys.argv[1:4])
