import subprocess
import sys

# CPython 3.11 and 3.12 allocate the instance dict inside object.__new__, after the new object is
# tracked and before its Rust state is written. Draining the dict free list makes that allocation
# go through the collector, and a threshold of 1 makes it collect. Only those two interpreters
# reach the window: scripts/opc_matrix.py runs this file on them.
SCRIPT = """
import gc, weakref
from rusty_pptx import Presentation
from rusty_pptx.package import Package

class Sub(Package):
    pass

gc.set_threshold(1, 1, 1)
for cls in (Package, Sub) * 150:
    hold = [{} for _ in range(100)]
    cls("x.pptx")
    del hold

prs = Presentation()
prs.me = prs
ref = weakref.ref(prs)
del prs
gc.collect()
assert ref() is None, "a cycle through a written package was not collected"
"""


def test_a_collection_during_construction_walks_no_unwritten_state():
    result = subprocess.run(
        [sys.executable, "-I", "-c", SCRIPT],
        check=False,
        capture_output=True,
        timeout=120,
    )
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
