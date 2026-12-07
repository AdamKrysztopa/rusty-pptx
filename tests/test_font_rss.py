"""Peak RSS of the Rust font metrics against python-pptx 1.0.2 with Pillow 13.0.0.

Both sides run the same workload in a fresh process: every font at sizes 1-72,
`getbbox` on every string and the process-cached `_rendered_size` on the first 100,
then a 936-character text measured 40 times at 6 sizes, which loads more than 65,536
glyphs per size.
The Rust side keeps one hinted font per (path, size) for the process, as
`_Fonts.fonts` does, so its memory per cached font must not exceed Pillow's.
The fonts include the drawn PostScript-flavoured faces (a CFF one, a CID-keyed one and a
CFF2 one) and a CFF face followed by 16 MB of padding, which a loader that copies the font
tables per face shows as memory.
"""

import json
import pathlib
import random
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import oracle_envs

FONT_DIR = REPO / "tests/corpus/fonts"
MINI_DIR = REPO / "tests/corpus/mini"
CFF_FACES = ("Mini-CFF-hinted.otf", "Mini-CID.otf", "Mini-CFF2.otf")
PADDING = 16 << 20
PRIVATE_FONT = REPO / "tests/private/calibriz.ttf"
ORACLE_SCRIPT = REPO / "tests/font_rss_oracle.py"
ALPHABETS = (
    (0x20, 0x7E),
    (0xC0, 0xFF),
    (0x100, 0x17F),
    (0x180, 0x24F),
    (0x370, 0x3FF),
    (0x400, 0x4FF),
)
STRING_COUNT = 100
RENDERED = 100
REPEAT_CHARS = 936
REPEAT_CALLS = 40
REPEAT_SIZES = list(range(1, 73, 12))


def windows_peak_working_set(handle: int) -> int:
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
            (name, ctypes.c_size_t)
            for name in (
                "PeakWorkingSetSize",
                "WorkingSetSize",
                "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage",
                "QuotaNonPagedPoolUsage",
                "PagefileUsage",
                "PeakPagefileUsage",
            )
        ]

    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    psapi.GetProcessMemoryInfo.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(Counters),
        wintypes.DWORD,
    ]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return counters.PeakWorkingSetSize


def peak_rss(command: list[str]) -> int:
    if sys.platform != "win32":
        return peak_rss_from_a_small_parent(command)
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL)
    process.wait()
    assert process.returncode == 0, command
    # Popen keeps its process handle open until the object is collected, so the
    # exited child's counters are still readable.
    return windows_peak_working_set(int(process._handle))


# On Linux a child's ru_maxrss starts at the resident size its parent had at exec, so measured from
# a large pytest worker both libraries read the worker's size and "does not exceed" passes
# vacuously. The same call from a small interpreter starts at that interpreter's size.
LAUNCHER = """
import os, subprocess, sys
process = subprocess.Popen(sys.argv[1:], stdout=subprocess.DEVNULL)
_, status, usage = os.wait4(process.pid, 0)
print(os.waitstatus_to_exitcode(status), usage.ru_maxrss)
"""


def peak_rss_from_a_small_parent(command: list[str]) -> int:
    done = subprocess.run(
        [sys.executable, "-I", "-S", "-c", LAUNCHER, *command],
        capture_output=True,
        text=True,
        check=True,
    )
    code, peak = map(int, done.stdout.split())
    assert code == 0, command
    return peak if sys.platform == "darwin" else peak * 1024


def build_example() -> pathlib.Path:
    built = subprocess.run(
        [
            "cargo",
            "build",
            "--release",
            "--locked",
            "-p",
            "rusty-pptx-core",
            "--example",
            "font_rss",
            "--message-format=json",
        ],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    )
    for line in built.stdout.splitlines():
        message = json.loads(line)
        if message.get("executable") and message["target"]["name"] == "font_rss":
            return pathlib.Path(message["executable"])
    raise AssertionError("cargo did not report the font_rss executable")


EMOJI = pathlib.Path("/System/Library/Fonts/Apple Color Emoji.ttc")
EMOJI_SIZES = [20, 26, 32, 40, 48, 52, 64, 96, 160]


def cff_faces(tmp_path: pathlib.Path) -> list[pathlib.Path]:
    padded = tmp_path / "Padded-CFF.otf"
    padded.write_bytes((MINI_DIR / CFF_FACES[0]).read_bytes() + bytes(PADDING))
    return [MINI_DIR / name for name in CFF_FACES] + [padded]


def workload(fonts=None, sizes=None, alphabets=ALPHABETS, extra_fonts=()) -> dict:
    rng = random.Random(20261119)
    strings = [
        "".join(
            chr(rng.randint(*rng.choice(alphabets))) for _ in range(rng.randint(0, 40))
        )
        for _ in range(STRING_COUNT)
    ]
    repeat = "".join(
        chr(rng.randint(*rng.choice(alphabets))) for _ in range(REPEAT_CHARS)
    )
    if fonts is None:
        fonts = sorted(FONT_DIR.glob("*.ttf")) + list(extra_fonts)
        if PRIVATE_FONT.exists():
            fonts.append(PRIVATE_FONT)
    return {
        "strings": strings,
        "sizes": sizes or list(range(1, 73)),
        "rendered": RENDERED,
        "repeat": {
            "text": repeat,
            "calls": REPEAT_CALLS,
            "sizes": REPEAT_SIZES if sizes is None else sizes[::3],
        },
        "fonts": [str(f) for f in fonts],
    }


def assert_rss_not_above_python_pptx(tmp_path, work):
    oracle = oracle_envs.venv_python(oracle_envs.ORACLE_VENV)
    assert oracle.exists(), "no .venv-oracle; run scripts/oracle_envs.py oracle"
    spec = tmp_path / "workload.json"
    spec.write_text(json.dumps(work), encoding="utf-8")

    rust = peak_rss([str(build_example()), str(spec)])
    pillow = peak_rss([str(oracle), str(ORACLE_SCRIPT), str(spec)])
    print(
        f"peak RSS: rusty {rust} B, python-pptx {pillow} B, ratio {rust / pillow:.3f}"
    )
    assert rust <= pillow, (
        f"rusty {rust} B > python-pptx {pillow} B ({rust / pillow:.3f}x)"
    )


def test_font_metrics_peak_rss_does_not_exceed_python_pptx(tmp_path):
    assert_rss_not_above_python_pptx(
        tmp_path, workload(extra_fonts=cff_faces(tmp_path))
    )


@pytest.mark.skipif(not EMOJI.exists(), reason="needs the macOS font Apple Color Emoji")
def test_a_large_bitmap_font_peak_rss_does_not_exceed_python_pptx(tmp_path):
    """Pillow reads a font from the file as FreeType asks; the 180 MB of Apple Color Emoji
    are not read whole, once per size, here either."""
    alphabets = ((0x20, 0x7E), (0x1F300, 0x1F64F), (0x1F680, 0x1F6FF))
    work = workload([EMOJI], EMOJI_SIZES, alphabets)
    assert_rss_not_above_python_pptx(tmp_path, work)


@pytest.mark.skipif(sys.platform == "win32", reason="wait4")
def test_the_peak_is_the_childs_under_a_large_parent():
    ballast = bytearray(256 << 20)
    for offset in range(0, len(ballast), 4096):
        ballast[offset] = 1
    peak = peak_rss([sys.executable, "-I", "-S", "-c", "pass"])
    del ballast
    assert peak < 128 << 20, peak
