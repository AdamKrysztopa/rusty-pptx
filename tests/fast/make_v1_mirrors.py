"""Freezes pickles of the pydantic and msgspec mirrors as a build before FP17 wrote them, of the
objects `objects.pickle` holds.

Run it only with the wheel of commit d840dcb1 installed:

    python tests/fast/make_v1_mirrors.py tests/fast/fixtures/v1
"""

from __future__ import annotations

import pathlib
import pickle
import sys

from rusty_pptx import fast
from rusty_pptx.fast import msgspec as mirror_msgspec
from rusty_pptx.fast import pydantic as mirror_pydantic


def main(folder: str) -> None:
    assert not hasattr(fast.Slide, "hidden"), "this wheel is newer than d840dcb1"
    target = pathlib.Path(folder)
    objects = pickle.loads((target / "objects.pickle").read_bytes())
    for name, mirror in (("pydantic", mirror_pydantic), ("msgspec", mirror_msgspec)):
        made = {
            deck: {
                "deck": mirror.from_native(held["deck"]),
                "slide_texts": tuple(map(mirror.from_native, held["slide_texts"])),
                "chart_data": tuple(map(mirror.from_native, held["chart_data"])),
            }
            for deck, held in objects.items()
        }
        (target / f"mirrors-{name}.pickle").write_bytes(pickle.dumps(made, protocol=4))


if __name__ == "__main__":
    main(sys.argv[1])
