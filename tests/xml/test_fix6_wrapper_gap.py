"""A reader between adoption and registry relocation can see a second wrapper."""

import json
import subprocess
import sys
import textwrap

import pytest

PROBE = textwrap.dedent(
    """
    import importlib
    import json
    import sys
    from concurrent.futures import ThreadPoolExecutor

    package = importlib.import_module(sys.argv[1])
    source, target = package.Presentation(), package.Presentation()
    left = source.slides.add_slide(source.slide_layouts[6])
    right = target.slides.add_slide(target.slide_layouts[6])
    original = left.shapes.add_textbox(0, 0, 1, 1)._element
    original.review_mark = "original wrapper"
    if sys.argv[2] == "renamed":
        original.tag = "{http://schemas.openxmlformats.org/presentationml/2006/main}pic"
    destination = right.shapes._spTree
    seen = []
    with ThreadPoolExecutor(max_workers=1) as reader:
        def read():
            seen.append(reader.submit(lambda: destination[-1]).result(timeout=5))
        if sys.argv[1] == "rusty_pptx":
            native = package._native
            native._rels_gap_for_test("moved", read)
            try:
                destination.append(original)
            finally:
                native._rels_gap_for_test("moved", None)
        else:
            destination.append(original)
            read()
    assert len(seen) == 1
    print(json.dumps([
        type(original).__name__,
        type(seen[0]).__name__,
        seen[0] is original,
        getattr(seen[0], "review_mark", None),
        destination[-1] is original,
    ]))
    """
)


@pytest.mark.parametrize("kind", ["stock", "renamed"])
def test_adoption_gap_exposes_a_second_wrapper_to_another_thread(kind):
    def observe(root):
        done = subprocess.run(
            [sys.executable, "-I", "-c", PROBE, root, kind],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return json.loads(done.stdout)

    assert observe("pptx") == ["CT_Shape", "CT_Shape", True, "original wrapper", True]
    wrapped_as = "CT_Picture" if kind == "renamed" else "CT_Shape"
    assert observe("rusty_pptx") == ["CT_Shape", wrapped_as, False, None, True]
