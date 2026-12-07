"""Threads add, read and delete slides while another runs the collector; run by
test_part_ownership.py in a process of its own, where a deadlock hits its timeout. Prints
"done" when every thread finished, nothing failed and no deleted slide's payload is left."""

from __future__ import annotations

import gc
import io
import sys
import threading
import time

from tests.binding_support import native
from tests.kit import ownership_cases as cases
from tests.kit.dropped_media import png

ROUNDS = 400


def main() -> int:
    # Hand the interpreter over as often as it allows, so deletions and releases interleave.
    sys.setswitchinterval(1e-6)
    shared = cases.Deck("rusty_pptx")
    len(shared.layout.shapes)
    shared.add("warm")
    shared.delete()
    shared.settle()
    before = native()._package_census(shared.prs.part.package)
    stop, failures = threading.Event(), []

    def own(label):
        try:
            deck = cases.Deck("rusty_pptx")
            for number in range(ROUNDS):
                text = f"{label} {number}"
                slide = deck.add(text)
                box = slide.shapes[-1]
                leaf = slide.element.xpath(".//a:t")[0]
                # A part of another kind goes with the slide, or from it.
                note = image = None
                if number % 3 == 0:
                    note = slide.notes_slide.notes_text_frame
                    note.text = text
                elif number % 3 == 1:
                    shade = io.BytesIO(png(number % 200))
                    image = slide.shapes.add_picture(shade, 0, 0)
                    rid = image.element.blip_rId
                    held = slide.part.related_part(rid)
                    image.element.getparent().remove(image.element)
                    slide.part.drop_rel(rid)
                    assert held.blob == png(number % 200)
                    del held, image
                deck.delete()
                del slide
                assert box.text_frame.text == leaf.text == text
                assert note is None or note.text == text
                del box, note
                assert leaf.text == text
        except Exception as error:  # noqa: BLE001
            failures.append(repr(error))

    def collect():
        count = 0
        while not stop.is_set():
            count += 1
            gc.collect(2 if count % 20 == 0 else 0)
            time.sleep(0.0002)

    workers = [threading.Thread(target=own, args=(name,)) for name in "ab"]
    collector = threading.Thread(target=collect)
    collector.start()
    for worker in workers:
        worker.start()
    for number in range(ROUNDS):
        shared.add(f"main {number}")
        shared.delete()
    for worker in workers:
        worker.join()
    stop.set()
    collector.join()
    shared.settle()
    after = native()._package_census(shared.prs.part.package)
    left = {k: after[k] - before[k] for k in after if k != "slots"}
    if failures or any(left.values()):
        print(failures[:3], left)
        return 1
    print("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
