"""The first failing depth of the native lazyproperty getters and `Video` factories is
python-pptx's.

Each case recurses through a user object in a fresh interpreter, once on python-pptx 1.0.2 and
once on rusty_pptx. The outcome is compared on every interpreter, the depth from 3.12 (before it
the recursion limit is one budget with C calls, which T13l owns).
"""

import subprocess
import sys

import pytest

PROBE = r"""
import importlib, sys

LAZY = {
    "gradient_stops": ("dml.fill", "_GradFill", "gradient_stops", "_gradFill"),
    "back_color": ("dml.fill", "_PattFill", "back_color", "_pattFill"),
    "patt_fore_color": ("dml.fill", "_PattFill", "fore_color", "_pattFill"),
    "solid_fore_color": ("dml.fill", "_SolidFill", "fore_color", "_solidFill"),
    "stop_color": ("dml.fill", "_GradientStop", "color", "_gs"),
    "line_color": ("dml.line", "LineFormat", "color", "fill"),
    "line_fill": ("dml.line", "LineFormat", "fill", "_get_or_add_ln"),
    "background_fill": ("slide", "_Background", "fill", "_cSld"),
}
root, case, limit = sys.argv[1], sys.argv[2], int(sys.argv[3])
depth = [0]
if case in LAZY:
    module, name, member, read = LAZY[case]
    cls = getattr(importlib.import_module(f"{root}.{module}"), name)

    def again(self):
        depth[0] += 1
        return getattr(Stand(), member)

    read_as = again if read == "_get_or_add_ln" else property(again)
    Stand = type("Stand", (), {member: vars(cls)[member], read: read_as})
    thunk = lambda: getattr(Stand(), member)
else:
    video = importlib.import_module(root + ".media").Video
    if case == "from_blob":

        class Sub(video):
            def __init__(self, *args):
                depth[0] += 1
                Sub.from_blob(b"x", None)

        thunk = lambda: Sub.from_blob(b"x", None)
    else:

        class Stream:
            def read(self):
                depth[0] += 1
                video.from_path_or_file_like(self, None)

        thunk = lambda: video.from_path_or_file_like(Stream(), None)
sys.setrecursionlimit(limit)
try:
    thunk()
    out = "returned"
except BaseException as exc:
    out = type(exc).__name__
finally:
    sys.setrecursionlimit(1000)
print(out, depth[0])
"""

CASES = (
    "gradient_stops",
    "back_color",
    "patt_fore_color",
    "solid_fore_color",
    "stop_color",
    "line_color",
    "line_fill",
    "background_fill",
    "from_blob",
    "from_path_or_file_like",
)


def reached(root, case, limit):
    done = subprocess.run(
        [sys.executable, "-c", PROBE, root, case, str(limit)],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    outcome, depth = done.stdout.split()
    return outcome, int(depth)


# Three consecutive limits: a charge split differently shows at one phase of the three.
@pytest.mark.parametrize("limit", [200, 201, 202, 600])
@pytest.mark.parametrize("case", CASES)
def test_recursion_stops_where_python_pptx_stops(case, limit):
    theirs = reached("pptx", case, limit)
    ours = reached("rusty_pptx", case, limit)
    assert theirs[0] == "RecursionError" and theirs[1] > 0
    assert ours[0] == theirs[0]
    if sys.version_info >= (3, 12):
        assert ours[1] == theirs[1]
