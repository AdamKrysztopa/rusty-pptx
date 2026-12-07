"""Threads over shared packages (run by test_thread_stress.py): saves, property reads, text
writes and the movement of elements between two packages in both lock orders.

    python -I tests/thread_stress_harness.py SCENARIO ROUNDS DUMP_AFTER_SECONDS [REPEATS]

Every loop is counted, so the packages stay small however long a run is. A hang is the parent's
to find; `faulthandler` writes every thread's stack to stderr shortly before it does. The last
line of a clean run is `ok <operations>`; a failed run ends stderr with one
`failed <thread> | <exception>` line per failure.
"""

from __future__ import annotations

import faulthandler
import gc
import io
import os
import sys
import threading
import traceback

LIBRARY = "rusty_pptx"
MOVERS = 3
"""Movers per direction; each owns the shapes it moves, so a lost or doubled shape is a bug."""
SLIDE_SHAPES = 6
JOIN_SECONDS = 3600.0


def deck(pptx, owner: str):
    """A presentation whose first slide holds this deck's own movable shapes and one with text."""
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    for index in range(MOVERS):
        slide.shapes.add_textbox(index, 0, 100, 100).name = f"{owner}-{index}"
    for index in range(SLIDE_SHAPES):
        box = slide.shapes.add_textbox(0, index, 100, 100)
        box.name = f"fixed-{owner}-{index}"
        box.text_frame.text = "start"
    table = slide.shapes.add_table(2, 2, 0, 0, 100, 100)
    table.name = f"table-{owner}"
    return prs


def tree_of(slide):
    return slide.element.xpath("p:cSld/p:spTree")[0]


def names(slide) -> list:
    return [shape.name for shape in slide.shapes]


class Run:
    def __init__(self, rounds: int):
        import rusty_pptx

        self.pptx = rusty_pptx
        self.rounds = rounds
        self.a, self.b = deck(rusty_pptx, "A"), deck(rusty_pptx, "B")
        # Looked up once: every `prs.slides` access renames the slide parts, in python-pptx
        # too, which races with `grow` removing a slide there.
        self.slide = {id(prs): prs.slides[0] for prs in (self.a, self.b)}
        self.tree = {key: tree_of(slide) for key, slide in self.slide.items()}
        self.failures: list = []
        """(thread, exception line, traceback) of each failure."""
        self.operations = 0
        self.counted = threading.Lock()

    def move(self, home, away, owner: str, index: int):
        """Carry one shape to the other package and back; keep reading it through the proxy
        taken before the first move."""
        shape = self.find(home, f"{owner}-{index}")
        element = shape.element

        def moving():
            for turn in range(self.rounds):
                self.tree[id(away)].append(element)
                assert shape.name == f"{owner}-{index}"
                shape.left = turn
                self.tree[id(home)].insert_element_before(element, "p:extLst")
                assert shape.left == turn
                yield

        return moving()

    def find(self, prs, name: str):
        """Looked up while the packages are still: a search that runs beside a move can walk
        into the other tree, in lxml as here."""
        return next(s for s in self.slide[id(prs)].shapes if s.name == name)

    def save(self, prs, owner: str):
        for turn in range(self.rounds):
            buffer = io.BytesIO()
            prs.save(buffer)
            if turn % 10 == 0:
                reopened = self.pptx.Presentation(io.BytesIO(buffer.getvalue()))
                saved = names(reopened.slides[0])
                fixed = [n for n in saved if n.startswith("fixed-")]
                assert fixed == [f"fixed-{owner}-{i}" for i in range(SLIDE_SHAPES)]
            yield

    def read(self, prs):
        for _ in range(self.rounds):
            for shape in self.slide[id(prs)].shapes:
                assert shape.name and shape.shape_id > 0
                _ = (shape.left, shape.top, shape.width, shape.height)
                if shape.has_text_frame:
                    _ = [r.text for p in shape.text_frame.paragraphs for r in p.runs]
                elif shape.has_table:
                    _ = [c.text for c in shape.table.iter_cells()]
            _ = (prs.slide_width, prs.core_properties.title)
            _ = [layout.name for layout in prs.slide_layouts]
            yield

    def write(self, prs, owner: str, writer: int):
        shape = self.find(prs, f"fixed-{owner}-{writer}")

        def writing():
            for turn in range(self.rounds):
                shape.text_frame.text = f"{writer}:{turn}"
                run = shape.text_frame.paragraphs[0].runs[0]
                run.font.bold = turn % 2 == 0
                assert shape.text_frame.text == f"{writer}:{turn}"
                prs.core_properties.title = f"{writer}:{turn}"
                yield

        return writing()

    def grow(self, prs):
        """Add a shape and remove it. Slides are not added or removed: a save writes member by
        member, here as in python-pptx, so a slide list changing under it can save a torn package."""
        shapes = self.slide[id(prs)].shapes
        for _ in range(self.rounds):
            box = shapes.add_textbox(0, 0, 1, 1)
            box.element.getparent().remove(box.element)
            yield

    def collect(self):
        for turn in range(self.rounds):
            if turn % 5 == 0:
                gc.collect()
            yield

    def fail(self, thread: str, exc: BaseException) -> None:
        line = traceback.format_exception_only(type(exc), exc)[-1].strip()
        self.failures.append((thread, line, "".join(traceback.format_exception(exc))))

    def threads(self, steps: list) -> None:
        start = threading.Barrier(len(steps))

        def body(step):
            try:
                start.wait(timeout=60)
                done = sum(1 for _ in step)
                with self.counted:
                    self.operations += done
            except BaseException as exc:  # noqa: BLE001
                self.fail(threading.current_thread().name, exc)

        started = [
            threading.Thread(target=body, args=(step,), name=step.__name__, daemon=True)
            for step in steps
        ]
        for thread in started:
            thread.start()
        for thread in started:
            thread.join(JOIN_SECONDS)

    def check_end(self) -> None:
        for prs, owner in ((self.a, "A"), (self.b, "B")):
            expected = [f"{owner}-{i}" for i in range(MOVERS)]
            for state in (prs, self.reopen(prs)):
                found = names(state.slides[0])
                mine = sorted(n for n in found if n[:2] == f"{owner}-")
                assert mine == expected, f"{owner}: {mine}"
                assert len(found) == MOVERS + SLIDE_SHAPES + 1, found
                assert len(state.slides) == 1, len(state.slides)

    def reopen(self, prs):
        buffer = io.BytesIO()
        prs.save(buffer)
        return self.pptx.Presentation(io.BytesIO(buffer.getvalue()))


def one_package(run: Run) -> list:
    return [
        run.save(run.a, "A"),
        run.save(run.a, "A"),
        run.read(run.a),
        run.read(run.a),
        run.write(run.a, "A", 0),
        run.write(run.a, "A", 1),
        run.grow(run.a),
        run.collect(),
    ]


def adoption(run: Run) -> list:
    """Both lock orders at once: A's shapes leave for B while B's leave for A."""
    steps = [run.save(run.a, "A"), run.save(run.b, "B"), run.collect()]
    for index in range(MOVERS):
        steps.append(run.move(run.a, run.b, "A", index))
        steps.append(run.move(run.b, run.a, "B", index))
    return steps


def mixed(run: Run) -> list:
    return adoption(run) + [
        run.write(run.a, "A", 0),
        run.write(run.b, "B", 0),
        run.write(run.b, "B", 1),
        run.grow(run.a),
    ]


def read_during_adoption(run: Run) -> list:
    return [run.save(run.b, "B"), run.move(run.b, run.a, "B", 2), run.read(run.b)]


SCENARIOS = {
    "one_package": one_package,
    "adoption": adoption,
    "mixed": mixed,
    "read_during_adoption": read_during_adoption,
}


def planted_deadlock() -> None:
    first, second = threading.Lock(), threading.Lock()
    both = threading.Barrier(2)

    def take(outer, inner):
        with outer:
            both.wait()
            with inner:
                pass

    pair = [
        threading.Thread(target=take, args=order, daemon=True)
        for order in ((first, second), (second, first))
    ]
    for thread in pair:
        thread.start()
    for thread in pair:
        thread.join()


def main(argv: list) -> int:
    scenario, rounds, dump_after = argv[1], int(argv[2]), float(argv[3])
    repeats = int(argv[4]) if len(argv) > 4 else 1
    faulthandler.enable()
    faulthandler.dump_traceback_later(dump_after, exit=False)
    sys.setswitchinterval(1e-5)
    if scenario == "planted_deadlock":
        planted_deadlock()
    elif scenario == "planted_failure":
        raise AssertionError("planted failure")
    elif scenario == "planted_crash":
        os.abort()
    operations = 0
    for _ in range(repeats):
        run = Run(rounds)
        run.threads(SCENARIOS[scenario](run))
        # A mover that died may have left its shape abroad; without one, the end state
        # is checked even beside other failures.
        if not any(thread == "moving" for thread, _, _ in run.failures):
            try:
                run.check_end()
            except Exception as exc:  # noqa: BLE001
                run.fail("end state", exc)
        if run.failures:
            for _, _, trace in run.failures:
                print(trace, file=sys.stderr)
            for thread, line, _ in run.failures:
                print(f"failed {thread} | {line}", file=sys.stderr)
            return 1
        operations += run.operations
    print(f"ok {operations}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
