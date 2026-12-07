"""T30b regression tests for the font-image group.

Each test pins a finding from findings-T30b-ruled.md (group font-image) and was verified red
before its fix. Crash, hang and memory-bound cases run in subprocesses with hard timeouts.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tarfile

import PIL
import pytest

needs_pillow_13 = pytest.mark.skipif(
    int(PIL.__version__.split(".")[0]) < 13,
    reason="python-pptx gets a Pillow older than 13 below CPython 3.11 (DIV-004), which answers this case differently",
)


@pytest.mark.parametrize("kind", ["wmf", "emf"])
@pytest.mark.parametrize("width,height", [(0, 1), (1, 0), (1, 1), (-1, 1)])
def test_t30b_289_metafile_zero_size_matches_platform(kind, width, height):
    import struct

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    from tests.oracle import images

    if kind == "wmf":
        blob = images.wmf(width * 20, height * 20)
    else:
        blob = bytearray(44)
        struct.pack_into("<I", blob, 0, 1)
        struct.pack_into("<iiii", blob, 8, 0, 0, width, height)
        struct.pack_into("<iiii", blob, 24, 0, 0, 2540, 2540)
        blob[40:44] = b" EMF"
        blob = bytes(blob)

    def outcome(cls):
        try:
            return ("ok", cls.from_blob(blob).size)
        except Exception as exc:  # noqa: BLE001 - compare the public exception class
            return ("error", type(exc).__name__)

    assert outcome(RImage) == outcome(PImage)


def test_fo02_png_compound_fan_out_finishes(tmp_path):
    import struct
    import zlib

    def chunk(tag, data):
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data))
        )

    # Six nested compound glyphs refer to a single 255x255 PNG 8**6 times.
    raw = (b"\0" + b"\0" * (255 * 4)) * 255
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 255, 255, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    metrics = struct.pack(">BBbbB", 255, 255, 0, 1, 5)
    data = bytearray(struct.pack(">I", 0x20000))
    offsets = [0]
    for child in range(3, 9):
        data += (
            metrics
            + b"\0"
            + struct.pack(">H", 8)
            + struct.pack(">Hbb", child, 0, 0) * 8
        )
        offsets.append(len(data) - 4)
    png_start = len(data)
    data += metrics + struct.pack(">I", len(png)) + png
    array = struct.pack(">HHIHHI", 2, 7, 16, 8, 8, 52)
    compound = struct.pack(">HHI", 1, 8, 4) + struct.pack(">7I", *offsets)
    leaf = struct.pack(">HHIII", 1, 17, png_start, 0, len(data) - png_start)
    hori = struct.pack(">bbBbbbbbbbbb", 10, -3, 8, 0, 0, 0, 0, 0, 10, -3, 0, 0)
    table = (
        struct.pack(">II", 0x20000, 1)
        + struct.pack(">IIII", 56, len(array + compound + leaf), 2, 0)
        + hori
        + bytes(12)
        + struct.pack(">HHBBBb", 2, 8, 12, 12, 32, 1)
        + array
        + compound
        + leaf
    )
    blob = bytearray(pathlib.Path("tests/corpus/mini/Mini-TT.ttf").read_bytes())
    # Add bitmap table records to a font with outlines without requiring fontTools.
    count = struct.unpack_from(">H", blob, 4)[0]
    records = [bytes(blob[12 + 16 * i : 28 + 16 * i]) for i in range(count)]
    shift = 32
    records = [
        r[:8] + struct.pack(">I", struct.unpack_from(">I", r, 8)[0] + shift) + r[12:]
        for r in records
    ]
    tail = bytes(blob[12 + 16 * count :])
    offset = len(blob) + shift
    records += [
        struct.pack(">4sIII", b"EBDT", 0, offset, len(data)),
        struct.pack(">4sIII", b"EBLC", 0, offset + len(data), len(table)),
    ]
    struct.pack_into(">H", blob, 4, count + 2)
    path = tmp_path / "png-fan-out.ttf"
    path.write_bytes(bytes(blob[:12]) + b"".join(sorted(records)) + tail + data + table)
    script = "from rusty_pptx.text.layout import TextFitter; import sys; TextFitter.best_fit_font_size('A',(10**9,10**9),12,sys.argv[1])"
    result = subprocess.run(
        [sys.executable, "-c", script, str(path)],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_t30b_168_bitmap_range_scans_have_bounded_work(tmp_path):
    import struct

    blob = bytearray(pathlib.Path("tests/corpus/hang/Mini-dag100.ttf").read_bytes())
    for record in range(12, 12 + struct.unpack_from(">H", blob, 4)[0] * 16, 16):
        if blob[record : record + 4] == b"EBLC":
            offset, length = struct.unpack_from(">II", blob, record + 8)
            break
    else:
        raise AssertionError("fixture has no EBLC")
    table = bytearray(blob[offset : offset + length])
    array, table_size, count = struct.unpack_from(">III", table, 8)
    added = 32
    for i in range(count):
        pos = array + i * 8 + 4
        struct.pack_into(
            ">I", table, pos, struct.unpack_from(">I", table, pos)[0] + 8 * added
        )
    table[array:array] = struct.pack(">HHI", 0, 0, 0) * added
    struct.pack_into(">III", table, 8, array, table_size + 8 * added, count + added)
    struct.pack_into(">II", blob, record + 8, len(blob), len(table))
    font = tmp_path / "bitmap-ranges.ttf"
    font.write_bytes(blob + table)
    script = "from rusty_pptx.text.layout import TextFitter; import sys; TextFitter.best_fit_font_size('A',(10**9,10**9),12,sys.argv[1])"
    result = subprocess.run(
        [sys.executable, "-c", script, str(font)],
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_t30b_165_cmap_shared_ranges_have_bounded_work(tmp_path):
    import struct

    records, selectors, ranges = 10000, 100, 5000
    inner = struct.pack(">I", ranges) + b"".join(
        i.to_bytes(3, "big") + b"\0" for i in range(ranges)
    )
    offset = 10 + 11 * selectors
    sub = struct.pack(">HII", 14, offset + len(inner), selectors)
    sub += b"".join(
        i.to_bytes(3, "big") + struct.pack(">II", offset, 0)
        for i in range(1, selectors + 1)
    )
    sub += inner
    cmap = (
        struct.pack(">HH", 0, records)
        + struct.pack(">HHI", 0, 5, 4 + 8 * records) * records
        + sub
    )
    blob = bytearray(pathlib.Path("tests/corpus/mini/Mini-TT.ttf").read_bytes())
    for p in range(12, 12 + struct.unpack_from(">H", blob, 4)[0] * 16, 16):
        if blob[p : p + 4] == b"cmap":
            struct.pack_into(">II", blob, p + 8, len(blob), len(cmap))
            break
    else:
        raise AssertionError("fixture has no cmap")
    font = tmp_path / "shared-cmap.ttf"
    font.write_bytes(blob + cmap)
    script = "from rusty_pptx.text.layout import TextFitter; import sys; TextFitter.best_fit_font_size('A',(10**9,10**9),12,sys.argv[1])"
    result = subprocess.run(
        [sys.executable, "-c", script, str(font)],
        capture_output=True,
        text=True,
        timeout=3,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_t30b_219_declaration_module_star_imports_match():
    import importlib

    import pptx
    import rusty_pptx

    for name in ("TYPE_CHECKING", "annotations", "__annotations__"):
        assert hasattr(pptx, name) and hasattr(rusty_pptx, name), name
    assert not hasattr(rusty_pptx, "MediaPart")
    modules = (
        "action",
        "api",
        "chart.axis",
        "chart.data",
        "chart.xlsx",
        "chart.chart",
        "chart.datalabel",
        "chart.legend",
        "chart.marker",
        "chart.plot",
        "chart.point",
        "chart.series",
        "dml.chtfmt",
        "dml.color",
        "dml.fill",
        "dml.line",
    )
    for name in modules:
        upstream, candidate = (
            importlib.import_module(f"{root}.{name}") for root in ("pptx", "rusty_pptx")
        )
        assert not hasattr(candidate, "__all__"), name
        expected = {key for key in vars(upstream) if not key.startswith("_")}
        actual = {key for key in vars(candidate) if not key.startswith("_")}
        assert expected == actual, name
    from rusty_pptx.chart.xlsx import Workbook as CandidateWorkbook
    from xlsxwriter import Workbook

    assert CandidateWorkbook is Workbook
    for name in ("ST_BarDir", "ST_Grouping"):
        for value in ("bar", "col", "clustered", "stacked", "bad", 1):
            outcomes = []
            for package in ("pptx", "rusty_pptx"):
                cls = getattr(importlib.import_module(f"{package}.chart.plot"), name)
                try:
                    outcomes.append(("ok", cls.to_xml(value)))
                except (TypeError, ValueError) as exc:
                    outcomes.append((type(exc).__name__, str(exc)))
            assert outcomes[0] == outcomes[1], (name, value)


def test_t30b_219_package_imports_without_optional_xlsxwriter():
    script = (
        "import sys; sys.modules['xlsxwriter'] = None; "
        "import rusty_pptx.chart.xlsx as x; assert not hasattr(x, 'Workbook')"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_t30b_218_bare_import_loads_upstream_modules():
    import json

    script = (
        "import importlib,json,sys; "
        "root=importlib.import_module(sys.argv[1]); "
        "print(json.dumps(sorted(k[len(root.__name__)+1:] for k in sys.modules "
        "if k.startswith(root.__name__+'.'))))"
    )
    modules = []
    for name in ("pptx", "rusty_pptx"):
        result = subprocess.run(
            [sys.executable, "-c", script, name],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        modules.append(set(json.loads(result.stdout)))
    root = pathlib.Path(__file__).resolve().parents[1] / "python" / "rusty_pptx"
    missing = {
        name
        for name in modules[0] - modules[1]
        if root.joinpath(*name.split(".")).with_suffix(".py").is_file()
        or root.joinpath(*name.split("."), "__init__.py").is_file()
    }
    assert not missing, sorted(missing)


def test_t30b_247_exception_alias_is_not_a_discoverable_module():
    import importlib
    import pkgutil

    import pptx
    import rusty_pptx

    for package in (pptx, rusty_pptx):
        names = {module.name for module in pkgutil.iter_modules(package.__path__)}
        assert "exceptions" not in names
        assert importlib.import_module(f"{package.__name__}.exceptions") is package.exc


def test_t30b_432_sdist_does_not_ship_example_with_missing_support(tmp_path):
    """A shipped example must not refer to the excluded test support module."""
    root = pathlib.Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "maturin", "sdist", "--out", str(tmp_path)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    with tarfile.open(next(tmp_path.glob("*.tar.gz"))) as archive:
        names = archive.getnames()
    example = "crates/rusty-pptx-core/examples/xlsx_cases.rs"
    support = "crates/rusty-pptx-core/tests/support/xlsx_cases.rs"
    assert not any(n.endswith(example) for n in names) or any(
        n.endswith(support) for n in names
    ), "sdist ships xlsx_cases example without its support module"


_GUARD_PAGE_PROBE = r"""
import ctypes
import importlib
import mmap
import sys

root = sys.argv[1]
nul_terminated = sys.argv[2] == "1"
mod_layout = importlib.import_module(f"{root}.text.layout")
mod_util = importlib.import_module(f"{root}.util")

page = mmap.PAGESIZE
mm = mmap.mmap(-1, page * 2)
mm[:page] = b"a" * (page - 1) + (b"\x00" if nul_terminated else b"a")

libc = ctypes.CDLL(None)
libc.mprotect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
libc.mprotect.restype = ctypes.c_int

buf = (ctypes.c_char * page).from_buffer(mm)
base_addr = ctypes.addressof(buf)
assert libc.mprotect(base_addr + page, page, 0) == 0


class Reader:
    def read(self):
        return buf


try:
    mod_layout.TextFitter.best_fit_font_size(
        "Hi", (mod_util.Inches(1), mod_util.Inches(1)), 12, Reader()
    )
    print("OK")
except BaseException as exc:
    print(f"{type(exc).__name__}: {exc}")
finally:
    libc.mprotect(base_addr + page, page, 3)
    del buf
    mm.close()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="mprotect guard page is POSIX-only")
def test_t30b_152_font_stream_buffer_does_not_read_past_end():
    """T30b-152 (p26-R1): read_only_bytes must use y# (length-bounded), not y (strlen).

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    guard-page ctypes array without trailing NUL raises OSError (no SIGBUS/SIGSEGV);
    control with trailing NUL also raises OSError.
    """
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    for nul_flag in ("0", "1"):
        theirs = subprocess.run(
            [sys.executable, "-I", "-c", _GUARD_PAGE_PROBE, "pptx", nul_flag],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert theirs.returncode == 0, theirs.stderr
        assert theirs.stdout.strip().startswith("OSError:"), theirs.stdout

        ours = subprocess.run(
            [sys.executable, "-I", "-c", _GUARD_PAGE_PROBE, "rusty_pptx", nul_flag],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert ours.returncode == 0, (
            f"child exited {ours.returncode} (nul={nul_flag}): {ours.stderr}"
        )
        assert ours.stdout.strip().startswith("OSError:"), ours.stdout


_CFF2_VSTORE_PROBE = r"""
import io
import resource
import struct
import sys

import rusty_pptx.text.layout as tl
import rusty_pptx.util as u


def build_cff2_repeated_vstore(num_offsets: int, region_count: int) -> bytes:
    # Minimal OTTO sfnt with head + hhea + maxp + hmtx + CFF2 so CffFont::load runs VStore::load.
    # CFF2 layout:
    #   4-byte header: major=2, minor=0, hdrSize=5, topDictSize
    #   Top DICT: charstrings_offset (op 17), vstore_offset (op 24), fdarray_offset (op 12 36)
    #   Global Subrs INDEX (empty: 4-byte count=0)
    #   CharStrings INDEX (1 empty charstring)
    #   FDArray INDEX (1 empty Font DICT)
    #   VStore (2-byte length + format=1 + regionListOff + dataCount + offsets[] + regionList + 1 VarData)
    def enc_int(v: int) -> bytes:
        return b"\x1d" + struct.pack(">i", v)

    # First pass to know Top DICT size: 3 ints (5 bytes each) + ops (1, 1, 2) = 19 bytes.
    top_dict_len = 19
    hdr_size = 5
    gsubr_off = hdr_size + top_dict_len
    gsubr = struct.pack(">I", 0)
    cs_off = gsubr_off + len(gsubr)
    cs = struct.pack(">IBBB", 1, 1, 1, 1)  # 1 empty charstring
    fd_off = cs_off + len(cs)
    fd = struct.pack(">IBBB", 1, 1, 1, 1)  # 1 empty font dict
    vstore_off = fd_off + len(fd)

    top_dict = (
        enc_int(cs_off) + b"\x11"
        + enc_int(vstore_off) + b"\x18"
        + enc_int(fd_off) + b"\x0c\x24"
    )
    assert len(top_dict) == top_dict_len

    # VStore: 2-byte outer length (skipped), then vs_offset:
    # format(2)=1, regionListOff(4), dataCount(2), dataOffsets(4 * num_offsets)
    region_list_off = 2 + 4 + 2 + 4 * num_offsets
    # RegionList: axisCount(2)=0, regionCount(2)=1
    region_list = struct.pack(">HH", 0, 1)
    vardata_off = region_list_off + len(region_list)
    # VarData: itemCount(2)=0, shortDeltaCount(2)=0, regionIndexCount(2)=region_count, regionIndices(2*region_count)=0
    vardata = struct.pack(">HHH", 0, 0, region_count) + (b"\x00\x00" * region_count)

    vstore = (
        b"\x00\x00"
        + struct.pack(">HIH", 1, region_list_off, num_offsets)
        + struct.pack(">I", vardata_off) * num_offsets
        + region_list
        + vardata
    )

    cff2 = struct.pack(">BBBH", 2, 0, hdr_size, top_dict_len) + top_dict + gsubr + cs + fd + vstore

    # Build minimal SFNT (OTTO) with CFF2 only (pure_cff path requires no head table!)
    # Wait: Face::open checks OTTO_TAG and calls init_cff -> CffFont::load directly!
    num_tables = 1
    header = struct.pack(">IHHHH", 0x4F54544F, num_tables, 16, 0, 0)
    table_off = 12 + 16 * num_tables
    record = struct.pack(">4sIII", b"CFF2", 0, table_off, len(cff2))
    return header + record + cff2


num_offsets = int(sys.argv[1])
region_count = int(sys.argv[2])
blob = build_cff2_repeated_vstore(num_offsets, region_count)

def peak_bytes():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
rss_before = peak_bytes()
try:
    tl.TextFitter.best_fit_font_size("A", (u.Inches(1), u.Inches(1)), 12, io.BytesIO(blob))
except BaseException as exc:
    outcome = f"{type(exc).__name__}: {exc}"
else:
    outcome = "OK"
rss_after = peak_bytes()
delta_mb = (rss_after - rss_before) / (1024 * 1024)
print(f"{delta_mb:.2f}|{outcome}")
"""


def test_t30b_156_cff2_vstore_repeated_offsets_bounded():
    """T30b-156 (p27-R1): CFF2 VStore::load must not allocate O(offsets * regions) memory."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    # Step 1: moderate count (3,000 * 65,535 * 2B ~= 393 MB unfixed) stays safely under 2 GB
    # even on unfixed code, while clearly exceeding the 50 MB delta threshold.
    for num_offsets, region_count in ((3_000, 65_535), (65_535, 65_535)):
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                _CFF2_VSTORE_PROBE,
                str(num_offsets),
                str(region_count),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        delta_str, outcome = done.stdout.strip().split("|", 1)
        delta_mb = float(delta_str)
        assert delta_mb < 50.0, (
            f"VStore::load grew RSS by {delta_mb:.2f} MB for "
            f"{num_offsets}x{region_count} ({outcome})"
        )


_CFF2_BLEND_PROBE = r"""
import io
import resource
import struct
import sys

import rusty_pptx.text.layout as tl
import rusty_pptx.util as u


def build_cff2_repeated_blend(repeats: int) -> bytes:
    def enc_int(v: int) -> bytes:
        return b"\x1d" + struct.pack(">i", v)

    # 512 zeros (byte 139), then `repeats` x (512 [248 148], blend [23]) against a 1-master store.
    priv_dict = (b"\x8b" * 512) + (bytes([248, 148, 23]) * repeats)

    top_dict_len = 19
    hdr_size = 5
    gsubr_off = hdr_size + top_dict_len
    gsubr = struct.pack(">I", 0)
    cs_off = gsubr_off + len(gsubr)
    cs = struct.pack(">IBBB", 1, 1, 1, 1)
    # VStore with 1 VarData of 0 region indices -> 1 master (len = 1).
    vstore_off = cs_off + len(cs)
    region_list_off = 2 + 4 + 2 + 4
    region_list = struct.pack(">HH", 0, 0)
    vardata_off = region_list_off + len(region_list)
    vardata = struct.pack(">HHH", 0, 0, 0)
    vstore = (
        b"\x00\x00"
        + struct.pack(">HIHI", 1, region_list_off, 1, vardata_off)
        + region_list
        + vardata
    )
    fd_off = vstore_off + len(vstore)
    # Font DICT has Private (size, offset, op 18): 5 + 5 + 1 = 11 bytes.
    # FDArray INDEX: count(4)=1, offSize(1)=1, offsets(2)=[1, 12], data(11). Total = 18 bytes.
    priv_off = fd_off + 18
    font_dict = enc_int(len(priv_dict)) + enc_int(priv_off) + b"\x12"
    assert len(font_dict) == 11
    fd = struct.pack(">IBBB", 1, 1, 1, 1 + len(font_dict)) + font_dict
    assert len(fd) == 18

    top_dict = (
        enc_int(cs_off) + b"\x11"
        + enc_int(vstore_off) + b"\x18"
        + enc_int(fd_off) + b"\x0c\x24"
    )
    cff2 = (
        struct.pack(">BBBH", 2, 0, hdr_size, top_dict_len)
        + top_dict
        + gsubr
        + cs
        + vstore
        + fd
        + priv_dict
    )
    header = struct.pack(">IHHHH", 0x4F54544F, 1, 16, 0, 0)
    record = struct.pack(">4sIII", b"CFF2", 0, 28, len(cff2))
    return header + record + cff2


repeats = int(sys.argv[1])
blob = build_cff2_repeated_blend(repeats)
def peak_bytes():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
rss_before = peak_bytes()
try:
    tl.TextFitter.best_fit_font_size("A", (u.Inches(1), u.Inches(1)), 12, io.BytesIO(blob))
except BaseException as exc:
    outcome = f"{type(exc).__name__}: {exc}"
else:
    outcome = "OK"
rss_after = peak_bytes()
delta_mb = (rss_after - rss_before) / (1024 * 1024)
print(f"{delta_mb:.2f}|{outcome}")
"""


def test_t30b_157_cff2_private_dict_blend_memory_bounded():
    """T30b-157 (p27-R2): CFF2 Private DICT blend must not retain dead values in side storage."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    # 60,000 repeats = 180 KB Private DICT; unfixed retains 30.7M i32s (>120 MB RSS).
    done = subprocess.run(
        [sys.executable, "-I", "-c", _CFF2_BLEND_PROBE, "60000"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    delta_str, outcome = done.stdout.strip().split("|", 1)
    delta_mb = float(delta_str)
    assert delta_mb < 30.0, (
        f"CFF2 blend grew RSS by {delta_mb:.2f} MB for 60,000 repeats ({outcome})"
    )


_CFF2_SUBRS_PROBE = r"""
import io
import resource
import struct
import sys

import rusty_pptx.text.layout as tl
import rusty_pptx.util as u


def build_cff2_shared_subrs(num_fds: int, num_subrs: int) -> bytes:
    def enc_int(v: int) -> bytes:
        return b"\x1d" + struct.pack(">i", v)

    top_dict_len = 20  # cs(6) + fdarray(7) + fdselect(7)
    hdr_size = 5
    gsubr_off = hdr_size + top_dict_len
    gsubr = struct.pack(">I", 0)
    cs_off = gsubr_off + len(gsubr)
    cs = struct.pack(">IBBB", 1, 1, 1, 1)  # 1 empty charstring
    # FDSelect format 0 for 1 glyph: [0, 0]
    fdselect_off = cs_off + len(cs)
    fdselect = bytes([0, 0])
    fd_off = fdselect_off + len(fdselect)

    # All num_fds Font DICTs are identical 11-byte Private(size, offset) entries pointing to the
    # same Private DICT right after FDArray.
    # FDArray INDEX: count(4) + offSize(1)=2 + (num_fds+1)*2 offsets + num_fds*11 bytes.
    fd_index_len = 4 + 1 + (num_fds + 1) * 2 + num_fds * 11
    priv_off = fd_off + fd_index_len
    # Private DICT: local_subrs_offset = len(priv_dict) = 6 (5-byte int + op 19)
    priv_dict = enc_int(6) + b"\x13"
    assert len(priv_dict) == 6

    font_dict = enc_int(len(priv_dict)) + enc_int(priv_off) + b"\x12"
    assert len(font_dict) == 11
    fd_offsets = b"".join(struct.pack(">H", 1 + i * 11) for i in range(num_fds + 1))
    fd_index = struct.pack(">IB", num_fds, 2) + fd_offsets + (font_dict * num_fds)
    assert len(fd_index) == fd_index_len

    # Local Subrs INDEX: count(4)=num_subrs, offSize(1)=1, (num_subrs+1) offsets [1..1, 2], 1 data byte (return=11).
    local_subrs = struct.pack(">IB", num_subrs, 1) + (b"\x01" * num_subrs) + b"\x02\x0b"

    top_dict = (
        enc_int(cs_off) + b"\x11"
        + enc_int(fd_off) + b"\x0c\x24"
        + enc_int(fdselect_off) + b"\x0c\x25"
    )
    assert len(top_dict) == top_dict_len

    cff2 = (
        struct.pack(">BBBH", 2, 0, hdr_size, top_dict_len)
        + top_dict
        + gsubr
        + cs
        + fdselect
        + fd_index
        + priv_dict
        + local_subrs
    )
    header = struct.pack(">IHHHH", 0x4F54544F, 1, 16, 0, 0)
    record = struct.pack(">4sIII", b"CFF2", 0, 28, len(cff2))
    return header + record + cff2


num_fds = int(sys.argv[1])
num_subrs = int(sys.argv[2])
blob = build_cff2_shared_subrs(num_fds, num_subrs)
def peak_bytes():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) << 10
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale
rss_before = peak_bytes()
try:
    tl.TextFitter.best_fit_font_size("A", (u.Inches(1), u.Inches(1)), 12, io.BytesIO(blob))
except BaseException as exc:
    outcome = f"{type(exc).__name__}: {exc}"
else:
    outcome = "OK"
rss_after = peak_bytes()
delta_mb = (rss_after - rss_before) / (1024 * 1024)
print(f"{delta_mb:.2f}|{outcome}")
"""


def test_t30b_158_cff2_shared_local_subrs_bounded():
    """T30b-158 (p27-R3): repeated CFF local Subrs INDEX must be shared and glyphs not cloned."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    # 256 FDs x 100,000 subrs: ~104 KB file; unfixed allocates ~205 MB + clone (~410 MB peak).
    done = subprocess.run(
        [sys.executable, "-I", "-c", _CFF2_SUBRS_PROBE, "256", "100000"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    delta_str, outcome = done.stdout.strip().split("|", 1)
    assert outcome == "OK", f"font failed to load: {outcome}"
    delta_mb = float(delta_str)
    assert delta_mb < 30.0, (
        f"CFF2 shared local subrs grew RSS by {delta_mb:.2f} MB ({outcome})"
    )


_FONT_REWRITE_PROBE = r"""
import pathlib
import shutil
import sys
import tempfile

import rusty_pptx.text.layout as tl

src = pathlib.Path(sys.argv[1])
text = "A " + " ".join(chr(c) for c in range(0x0410, 0x0430))


class RewriteOnFirstCompare:
    def __init__(self, path: pathlib.Path, limit: int, truncate: bool):
        self.path = path
        self.limit = limit
        self.truncate = truncate
        self.done = False

    def __ge__(self, other):
        if not self.done:
            self.done = True
            if self.truncate:
                with open(self.path, "r+b") as fh:
                    fh.truncate(0)
            else:
                size = self.path.stat().st_size
                with open(self.path, "r+b") as fh:
                    fh.seek(0)
                    fh.write(b"\x00" * size)
                    fh.flush()
        return self.limit >= other


with tempfile.TemporaryDirectory() as tmp:
    copy_a = pathlib.Path(tmp) / "intact.ttf"
    copy_b = pathlib.Path(tmp) / "rewritten.ttf"
    copy_c = pathlib.Path(tmp) / "truncated.ttf"
    shutil.copy2(src, copy_a)
    shutil.copy2(src, copy_b)
    shutil.copy2(src, copy_c)
    expected = tl.TextFitter.best_fit_font_size(text, (10**9, 10**9), 18, str(copy_a))
    got_rewrite = tl.TextFitter.best_fit_font_size(
        text, (RewriteOnFirstCompare(copy_b, 10**9, False), 10**9), 18, str(copy_b)
    )
    got_trunc = tl.TextFitter.best_fit_font_size(
        text, (RewriteOnFirstCompare(copy_c, 10**9, True), 10**9), 18, str(copy_c)
    )
    print(f"{expected}|{got_rewrite}|{got_trunc}")
"""


def test_t30b_164_font_file_mapping_survives_in_place_rewrite():
    """T30b-164 (S167): font Bytes::map must not expose open fonts to truncation/rewrite faults."""
    font_path = os.path.abspath("tests/corpus/fonts/DejaVuSans.ttf")
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    done = subprocess.run(
        [sys.executable, "-I", "-c", _FONT_REWRITE_PROBE, font_path],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, f"child exited {done.returncode}: {done.stderr}"
    expected, got_rewrite, got_trunc = done.stdout.strip().split("|", 2)
    assert got_rewrite == expected, (
        f"rewrite altered open font: {got_rewrite} != {expected}"
    )
    assert got_trunc == expected, (
        f"truncation altered open font: {got_trunc} != {expected}"
    )


_EPS_PANIC_PROBE = r"""
import importlib
import sys

root = sys.argv[1]
case = sys.argv[2]
mod = importlib.import_module(f"{root}.parts.image")
payloads = {
    "begin_binary": (
        b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n%%EndComments\n\n"
        b"%%BeginBinary:0\n%%\n"
    ),
    "imagedata": (
        b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n"
        b"%ImageData: 1 2 3 4\nx\n\n%\n"
    ),
}
img = mod.Image.from_blob(payloads[case])
try:
    img.size
    print("OK")
except BaseException as exc:
    print(f"{type(exc).__name__}|{exc}")
"""


def _eps_short_line_probe(library, case):
    return subprocess.run(
        [sys.executable, "-I", "-c", _EPS_PANIC_PROBE, library, case],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    "case", [pytest.param("begin_binary", marks=needs_pillow_13), "imagedata"]
)
def test_t30b_171_oracle_eps_short_line_raises_value_error(case):
    theirs = _eps_short_line_probe("pptx", case)
    assert theirs.returncode == 0, theirs.stderr
    assert theirs.stdout.startswith("ValueError|"), theirs.stdout


@pytest.mark.parametrize("case", ["begin_binary", "imagedata"])
def test_t30b_171_eps_short_line_reusing_buffer_does_not_panic(case):
    """T30b-171 (p30-R1): EPS short line after %%BeginBinary:/%ImageData: must not panic."""
    ours = _eps_short_line_probe("rusty_pptx", case)
    assert ours.returncode == 0, f"child exited {ours.returncode}: {ours.stderr}"
    assert ours.stdout.startswith("ValueError|"), ours.stdout


_AVIF_PANIC_PROBE = r"""
import importlib
import struct
import sys

root = sys.argv[1]
mod = importlib.import_module(f"{root}.parts.image")
blob = (
    struct.pack(">I4s4sI", 16, b"ftyp", b"avif", 0)
    + struct.pack(">I4sQ", 1, b"meta", (1 << 64) - 16)
    + b"\x00" * 16
)
img = mod.Image.from_blob(blob)
try:
    img.size
    print("OK")
except BaseException as exc:
    print(f"{type(exc).__name__}|{exc}")
"""


def test_t30b_172_avif_largesize_overflow_does_not_panic():
    """T30b-172 (p30-R2): AVIF 64-bit largesize box must not overflow or panic."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    theirs = subprocess.run(
        [sys.executable, "-I", "-c", _AVIF_PANIC_PROBE, "pptx"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert theirs.returncode == 0, theirs.stderr
    theirs_cls, _ = theirs.stdout.strip().split("|", 1)
    assert theirs_cls == "UnidentifiedImageError", theirs.stdout

    ours = subprocess.run(
        [sys.executable, "-I", "-c", _AVIF_PANIC_PROBE, "rusty_pptx"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert ours.returncode == 0, f"child exited {ours.returncode}: {ours.stderr}"
    ours_cls, _ = ours.stdout.strip().split("|", 1)
    assert ours_cls == theirs_cls, f"expected {theirs_cls}, got {ours.stdout}"


def test_t30b_154_core_has_no_global_font_cache():
    """T30b-154 (p26-R3, p28-R3, S169): core fonts must not hold unbounded process-global cache."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    metrics_src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/fonts/metrics.rs"),
        encoding="utf-8",
    ).read()
    mod_src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/fonts/mod.rs"),
        encoding="utf-8",
    ).read()
    assert "static FONTS" not in metrics_src, (
        "process-global FONTS cache remains in core"
    )
    assert "pub fn rendered_size(path:" not in metrics_src, (
        "unbounded free rendered_size API remains in core"
    )
    assert "rendered_size" not in mod_src, (
        "rendered_size is still re-exported from fonts::mod"
    )


_SPIDER_PROBE = r"""
import struct
import sys
from rusty_pptx.parts.image import Image

cases = [(2**100, 2**28 + 32, 2**105), (2.9e38, 1, 3.0e38)]
h = [0.0] * 27
labrec, lenbyt, labbyt = cases[int(sys.argv[1])]
for i, value in {1: 1, 2: 10, 5: 1, 12: 10, 13: labrec, 22: labbyt, 23: lenbyt}.items():
    h[i - 1] = value
try:
    print('size:', Image.from_blob(struct.pack('>27f', *h)).size)
except BaseException as exc:
    print(type(exc).__name__)
"""


@pytest.mark.parametrize("case", [0, 1])
def test_t30b_173_spider_large_header(case):
    # Oracle: python-pptx 1.0.2, Pillow 13.0.0, Python 3.13.18: UnidentifiedImageError.
    done = subprocess.run(
        [sys.executable, "-I", "-c", _SPIDER_PROBE, str(case)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "UnidentifiedImageError", done.stdout


@pytest.mark.parametrize(
    "text", ["2003-12-31T 1:02:03Z", "2003-12-31T 1:02:03", "2003-12-31T 9:00:00-01:00"]
)
def test_t30b_095_space_padded_hour(text):
    # Oracle probe, Python 3.13.18 and python-pptx 1.0.2: 01:02:03, 01:02:03, 10:00:00.
    import pptx
    import rusty_pptx
    from pptx.oxml.ns import qn

    def created(package):
        props = package.Presentation().core_properties
        props._element.find(qn("dcterms:created")).text = text
        return props.created

    assert created(rusty_pptx) == created(pptx)


def test_t30b_110_native_size_large_px_no_overflow():
    """T30b-110 (p19-R1, p31-R2): ImagePart._native_size must not overflow u128 on huge _px_size.

    Oracle probe (python-pptx 1.0.2):
    _px_size = (10**33, 2**126), _dpi = (72, 72) ->
    (12699999999999999638540983853001998336, 1080396514973979621496214378595864071372800).
    """
    import pptx
    import rusty_pptx

    from tests.oracle import images

    png = images.png(1, 1)

    def native_size(pkg):
        class BigImagePart(pkg.parts.image.ImagePart):
            @property
            def _px_size(self):
                return (10**33, 2**126)

            @property
            def _dpi(self):
                return (72, 72)

        prs = pkg.Presentation()
        part = BigImagePart.new(prs.part.package, pkg.parts.image.Image.from_blob(png))
        return part._native_size

    expected = native_size(pptx)
    assert expected == (
        12699999999999999638540983853001998336,
        1080396514973979621496214378595864071372800,
    )
    assert native_size(rusty_pptx) == expected


def _build_otf_cff(
    charstrings: list[bytes],
    sids: list[int],
    priv_extra: bytes = b"",
    advance: int = 100,
) -> bytes:
    import struct

    def enc_cff_int(v: int) -> bytes:
        if -107 <= v <= 107:
            return bytes([v + 139])
        if 108 <= v <= 1131:
            v -= 108
            return bytes([247 + (v >> 8), v & 0xFF])
        if -1131 <= v <= -108:
            v = -v - 108
            return bytes([251 + (v >> 8), v & 0xFF])
        return b"\x1d" + struct.pack(">i", v)

    def cff_index(items: list[bytes]) -> bytes:
        if not items:
            return struct.pack(">H", 0)
        total = sum(len(x) for x in items) + 1
        off_size = 1 if total < 256 else (2 if total < 65536 else 4)
        fmt = {1: ">B", 2: ">H", 4: ">I"}[off_size]
        offs, pos = [], 1
        for x in items:
            offs.append(struct.pack(fmt, pos))
            pos += len(x)
        offs.append(struct.pack(fmt, pos))
        return (
            struct.pack(">HB", len(items), off_size) + b"".join(offs) + b"".join(items)
        )

    n_glyphs = len(charstrings)
    hdr = b"\x01\x00\x04\x01"
    name_idx = cff_index([b"TestFont"])
    str_idx = cff_index([])
    gsubr_idx = cff_index([])
    charset = b"\x00" + b"".join(struct.pack(">H", s) for s in sids)
    cs_idx = cff_index(charstrings)
    priv = enc_cff_int(advance) + b"\x14" + priv_extra
    cs_off = charset_off = priv_off = 0
    for _ in range(3):
        top_dict = (
            enc_cff_int(charset_off)
            + b"\x0f"
            + enc_cff_int(cs_off)
            + b"\x11"
            + enc_cff_int(len(priv))
            + enc_cff_int(priv_off)
            + b"\x12"
        )
        top_idx = cff_index([top_dict])
        base = len(hdr) + len(name_idx) + len(top_idx) + len(str_idx) + len(gsubr_idx)
        charset_off = base
        cs_off = charset_off + len(charset)
        priv_off = cs_off + len(cs_idx)
    cff = hdr + name_idx + top_idx + str_idx + gsubr_idx + charset + cs_idx + priv
    head = bytearray(54)
    struct.pack_into(">IIHH", head, 0, 0x00010000, 0x00010000, 0, 0)
    struct.pack_into(">IHH", head, 12, 0x5F0F3CF5, 0, 1000)
    struct.pack_into(">hhhh", head, 36, -500, -500, 2000, 2000)
    struct.pack_into(">HHH", head, 44, 0, 8, 2)
    hhea = struct.pack(
        ">IhhhHhhhhhhhhhhhH",
        0x00010000,
        800,
        -200,
        0,
        1000,
        0,
        0,
        0,
        1,
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        n_glyphs,
    )
    maxp = struct.pack(">IH", 0x00005000, n_glyphs)
    hmtx = struct.pack(">Hh", advance, 0) * n_glyphs
    end_c = 65 + n_glyphs - 2
    sub = (
        struct.pack(">HHHHHHHHHH", 4, 32, 0, 4, 4, 1, 0, end_c, 0xFFFF, 0)
        + struct.pack(">HH", 65, 0xFFFF)
        + struct.pack(">hh", 1 - 65, 1)
        + struct.pack(">HH", 0, 0)
    )
    cmap = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + sub
    post = struct.pack(">I", 0x00030000) + b"\x00" * 28
    tables = sorted(
        [
            (b"CFF ", bytes(cff)),
            (b"cmap", cmap),
            (b"head", bytes(head)),
            (b"hhea", hhea),
            (b"hmtx", hmtx),
            (b"maxp", maxp),
            (b"post", post),
        ]
    )
    n = len(tables)
    sfnt = bytearray(struct.pack(">IHHHH", 0x4F54544F, n, 64, 2, n * 16 - 64))
    off = 12 + 16 * n
    recs = bytearray()
    body = bytearray()
    for tag, data in tables:
        recs += struct.pack(">4sIII", tag, 0, off, len(data))
        body += data
        pad = (-len(data)) & 3
        body += b"\x00" * pad
        off += len(data) + pad
    return bytes(sfnt + recs + body)


def _enc_cs_int(v: int) -> bytes:
    import struct

    if -107 <= v <= 107:
        return bytes([v + 139])
    if -32768 <= v <= 32767:
        return b"\x1c" + struct.pack(">h", v)
    return b"\xff" + struct.pack(">i", v)


def test_t30b_159_cff_seac_isolates_storage(tmp_path):
    """T30b-159 (p27-R4): seac components start with fresh storage and instruction budget.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    glyph C puts 800 into storage[0] then invokes seac('A', 'B') where A shifts by storage[0];
    Pillow bbox C@100 is (0, 70, 10, 80) and best_fit_font_size('C', (30*12700, 10**9), 100) == 100.
    """
    import pptx.text.layout as ptl
    import rusty_pptx.text.layout as tl

    cs_notdef = b"\x0e"
    cs_a = (
        _enc_cs_int(0)
        + b"\x0c\x15"  # 0 get
        + _enc_cs_int(0)
        + b"\x15"  # rmoveto
        + _enc_cs_int(100)
        + b"\x06"
        + _enc_cs_int(100)
        + b"\x07"
        + _enc_cs_int(-100)
        + b"\x06"
        + b"\x0e"
    )
    cs_b = b"\x0e"
    cs_c = (
        _enc_cs_int(800)
        + _enc_cs_int(0)
        + b"\x0c\x14"  # 800 0 put
        + _enc_cs_int(0)
        + _enc_cs_int(0)
        + _enc_cs_int(65)
        + _enc_cs_int(66)
        + b"\x0e"
    )
    font = tmp_path / "seac.otf"
    font.write_bytes(_build_otf_cff([cs_notdef, cs_a, cs_b, cs_c], [34, 35, 36]))
    expected = ptl.TextFitter.best_fit_font_size(
        "C", (30 * 12700, 10**9), 100, str(font)
    )
    assert expected == 100
    assert (
        tl.TextFitter.best_fit_font_size("C", (30 * 12700, 10**9), 100, str(font))
        == expected
    )


def test_t30b_160_cff_flex1_int32_min_axis_decision(tmp_path):
    """T30b-160 (p27-R5): flex1 must use 32-bit wrapping abs like FreeType cf2_fixedAbs.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    When vals[10] - cur.0 == INT32_MIN (-32768.0 in 16.16), FreeType's cf2_fixedAbs
    yields INT32_MIN (< |dy|), choosing the y branch so cur.x returns to 16384 and the
    trailing hlineto(10000) reaches x=26384 (Pillow bbox@100: (-1639, -1941, 2639, 80)).
    """
    import pptx.text.layout as ptl
    import rusty_pptx.text.layout as tl

    cs_flex1 = (
        _enc_cs_int(16384)
        + _enc_cs_int(0)
        + b"\x15"
        + _enc_cs_int(-16384)
        + _enc_cs_int(20)
        + _enc_cs_int(-16384)
        + _enc_cs_int(20)
        + _enc_cs_int(0)
        + _enc_cs_int(20)
        + _enc_cs_int(0)
        + _enc_cs_int(20)
        + _enc_cs_int(0)
        + _enc_cs_int(20)
        + _enc_cs_int(20000)
        + b"\x0c\x25"
        + _enc_cs_int(10000)
        + b"\x06"
        + _enc_cs_int(100)
        + b"\x07"
        + b"\x0e"
    )
    font = tmp_path / "flex1.otf"
    font.write_bytes(_build_otf_cff([b"\x0e", cs_flex1], [34], advance=1000))
    extents = (3500 * 12700, 10**9)

    def run(mod):
        try:
            return (
                "ok",
                mod.TextFitter.best_fit_font_size("A", extents, 100, str(font)),
            )
        except BaseException as exc:  # noqa: BLE001
            return ("err", type(exc).__name__)

    expected = run(ptl)
    assert expected == ("err", "TypeError")
    assert run(tl) == expected


def test_t30b_161_cff_random_advances_subfont_seed(tmp_path):
    """T30b-161 (p27-R6, S168): CFF random (12 23) must push (seed & 0xFFFF) + 1 and advance seed.

    Oracle probe (FreeType 2.14.3 bundled in Pillow 13.0.0 with random-seed=0):
    default seed 987654321 -> first draw (987654321 & 0xFFFF) + 1 = 26753 / 65536 ~= 0.4082;
    multiplied by 10000 at 100 pt -> x ~= 408 px, so cx=50 px fails to fit (TypeError) while
    unfixed rusty_pptx pushes constant 1/65536 (x ~= 10 px) and returns 100.
    """
    import rusty_pptx.text.layout as tl

    cs_rand = (
        b"\x0c\x17"
        + _enc_cs_int(10000)
        + b"\x0c\x18"
        + _enc_cs_int(0)
        + b"\x15"
        + _enc_cs_int(10)
        + b"\x06"
        + _enc_cs_int(10)
        + b"\x07"
        + _enc_cs_int(-10)
        + b"\x06"
        + b"\x0e"
    )
    font = tmp_path / "rand.otf"
    font.write_bytes(_build_otf_cff([b"\x0e", cs_rand], [34]))
    with pytest.raises(TypeError):
        tl.TextFitter.best_fit_font_size("A", (50 * 12700, 10**9), 100, str(font))


def test_t30b_162_cff_loader_uses_platform_ft_long_width():
    """T30b-162 (p27-R7, S166): CFF DICT loader must follow platform FT_Long width (32-bit Windows)."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/fonts/cff.rs"),
        encoding="utf-8",
    ).read()
    assert "i64::MAX / POWER_TENS" not in src, (
        "CFF fixed-point overflow limits still hard-code 64-bit i64::MAX on Windows"
    )
    assert "cfg!(windows)" in src or "cfg(windows)" in src, (
        "CFF loader does not model Windows 32-bit FT_Long width"
    )


@pytest.mark.parametrize(
    "library", [pytest.param("pptx", marks=needs_pillow_13), "rusty_pptx"]
)
def test_t30b_166_cff_memo_does_not_truncate_advance(tmp_path, library):
    """T30b-166 (p28-R2): glyph memo must keep i64 advance so replayed loads keep range checks.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    CFF font with head.unitsPerEm=16 and hmtx advance=65535 at 16385 px raises
    OSError('invalid argument'); unfixed rusty_pptx truncates advance modulo 2^32 in Packed
    and returns 16385.
    """
    import importlib
    import struct

    layout = importlib.import_module(f"{library}.text.layout")

    blob = bytearray(_build_otf_cff([b"\x0e", b"\x0e"], [34], advance=65535))
    # Patch head.unitsPerEm (offset 18 in head table) to 16.
    num_tables = struct.unpack_from(">H", blob, 4)[0]
    for i in range(num_tables):
        tag, _chk, off, _ln = struct.unpack_from(">4sIII", blob, 12 + i * 16)
        if tag == b"head":
            struct.pack_into(">H", blob, off + 18, 16)
            break
    font = tmp_path / "big_adv.otf"
    font.write_bytes(bytes(blob))

    with pytest.raises(OSError, match="invalid argument"):
        layout.TextFitter.best_fit_font_size("A", (10**18, 10**18), 16385, str(font))


def test_t30b_167_memo_flag_replay_test_asserts_premises():
    """T30b-167 (p28-R4): remembered_loads_leave_the_loaders_flags_as_running_them_does must assert memo hits with flags and state dependence."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/fonts/metrics.rs"),
        encoding="utf-8",
    ).read()
    start = src.index(
        "fn remembered_loads_leave_the_loaders_flags_as_running_them_does()"
    )
    end = src.index("\n    /// The glyphs the automatic hinter", start)
    body = src[start:end]
    assert "remembered(&kept.memo)" in body, (
        "test does not assert memo remembered loads"
    )
    assert "flags.is_empty()" in body, (
        "test does not assert remembered loads carried slot flags"
    )
    assert "assert_ne!" in body, "test does not pin that À depends on earlier loads"


def test_t30b_169_font_png_enforces_declared_zlib_window(tmp_path):
    """T30b-169 (p29-R2, S165): embedded font PNG must enforce declared zlib window size.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0 on Mini-png.ttf glyph 1 U+0100 at 9 px):
    - 32x8 RGBA with repeat distance 258, cinfo=0 (256B window) -> OSError('broken file')
    - 32x8 RGBA with repeat distance 258, cinfo=1 (512B window) -> succeeds (returns 9)
    - 32x8 RGBA with repeat distance 516, cinfo=1 (512B window) -> OSError('broken file')
    - 32x8 RGBA with repeat distance 516, cinfo=2 (1024B window) -> succeeds (returns 9)
    """
    import struct
    import zlib

    import pptx.text.layout as ptl
    import rusty_pptx.text.layout as tl

    def make_png(w, h, raw_rows, cinfo):
        comp = zlib.compressobj(level=9, method=zlib.DEFLATED, wbits=-15)
        deflated = comp.compress(raw_rows) + comp.flush()
        cmf = (cinfo << 4) | 8
        flg = (31 - (cmf * 256) % 31) % 31
        adler = zlib.adler32(raw_rows) & 0xFFFFFFFF
        zdata = bytes([cmf, flg]) + deflated + struct.pack(">I", adler)

        def chunk(tag, body):
            return (
                struct.pack(">I", len(body))
                + tag
                + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zdata)
            + chunk(b"IEND", b"")
        )

    def patch_sbix(font_bytes, new_png):
        data = bytearray(font_bytes)
        nt = struct.unpack_from(">H", data, 4)[0]
        tbls = []
        for i in range(nt):
            tag, _chk, off, ln = struct.unpack_from(">4sIII", data, 12 + i * 16)
            tbls.append([tag, bytearray(data[off : off + ln])])
        ng = next(struct.unpack_from(">H", b, 4)[0] for t, b in tbls if t == b"maxp")
        for item in tbls:
            if item[0] == b"sbix":
                sbix = item[1]
                s_off = struct.unpack_from(">I", sbix, 8)[0]
                offs = list(struct.unpack_from(f">{ng + 1}I", sbix, s_off + 4))
                g1_start = s_off + offs[1]
                g1_end = s_off + offs[2]
                g1_hdr = bytes(sbix[g1_start : g1_start + 8])
                delta = (8 + len(new_png)) - (g1_end - g1_start)
                new_sbix = bytearray(sbix[:g1_start]) + g1_hdr + new_png + sbix[g1_end:]
                for k in range(2, ng + 1):
                    offs[k] += delta
                struct.pack_into(f">{ng + 1}I", new_sbix, s_off + 4, *offs)
                item[1] = new_sbix
        out = bytearray(data[:12])
        off = 12 + 16 * nt
        recs = bytearray()
        body = bytearray()
        for tag, tbl in tbls:
            recs += struct.pack(">4sIII", tag, 0, off, len(tbl))
            body += tbl
            pad = (-len(tbl)) & 3
            body += b"\x00" * pad
            off += len(tbl) + pad
        return bytes(out + recs + body)

    base = open("tests/corpus/mini/Mini-png.ttf", "rb").read()  # noqa: SIM115
    r0 = bytes([0]) + bytes((i * 37 + 1) & 0xFF for i in range(128))
    r1 = bytes([0]) + bytes((i * 53 + 7) & 0xFF for i in range(128))
    r2 = bytes([0]) + bytes((i * 71 + 13) & 0xFF for i in range(128))
    r3 = bytes([0]) + bytes((i * 89 + 19) & 0xFF for i in range(128))
    ch = "\u0100"

    cases = [
        ("d258_w256", (r0, r1) * 4, 0, True),
        ("d258_w512", (r0, r1) * 4, 1, False),
        ("d516_w512", (r0, r1, r2, r3) * 2, 1, True),
        ("d516_w1024", (r0, r1, r2, r3) * 2, 2, False),
    ]
    for name, rows, cinfo, should_fail in cases:
        p = tmp_path / f"{name}.ttf"
        p.write_bytes(patch_sbix(base, make_png(32, 8, b"".join(rows), cinfo)))
        if should_fail:
            with pytest.raises(OSError, match="broken file"):
                ptl.TextFitter.best_fit_font_size(ch, (10**9, 10**9), 9, str(p))
            with pytest.raises(OSError, match="broken file"):
                tl.TextFitter.best_fit_font_size(ch, (10**9, 10**9), 9, str(p))
        else:
            expected = ptl.TextFitter.best_fit_font_size(ch, (10**9, 10**9), 9, str(p))
            assert (
                tl.TextFitter.best_fit_font_size(ch, (10**9, 10**9), 9, str(p))
                == expected
            )


def test_t30b_170_post_v2_last_name_runs_to_nul(tmp_path):
    """T30b-170 (p29-R3): post v2.0 last loaded glyph name runs to NUL/EOF like FreeType.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0 on Mini-TT.ttf without cmap):
    With post v2.0 indices [0, 258, 259, ...] and names ['A', 'B', 'C'], FreeType leaves
    'B' as 'B\\x01C' so 'B' resolves to .notdef (narrower than glyph 2), whereas without 'C'
    both resolve 'B' to glyph 2.
    """
    import struct

    import pptx.text.layout as ptl
    import rusty_pptx.text.layout as tl

    def build_post_font(extra_name: bytes) -> bytes:
        base = open("tests/corpus/mini/Mini-TT.ttf", "rb").read()  # noqa: SIM115
        nt = struct.unpack_from(">H", base, 4)[0]
        tbls = []
        for i in range(nt):
            tag, _chk, off, ln = struct.unpack_from(">4sIII", base, 12 + i * 16)
            if tag == b"cmap":
                continue
            tbls.append([tag, bytearray(base[off : off + ln])])
        ng = next(struct.unpack_from(">H", b, 4)[0] for t, b in tbls if t == b"maxp")
        indices = [0, 258, 259] + [0] * (ng - 3)
        strings = b"\x01A\x01B" + extra_name
        post = (
            struct.pack(">I", 0x00020000)
            + b"\x00" * 28
            + struct.pack(">H", ng)
            + b"".join(struct.pack(">H", idx) for idx in indices)
            + strings
        )
        tbls = [[t, bytearray(post) if t == b"post" else b] for t, b in tbls]
        n = len(tbls)
        hdr = bytearray(struct.pack(">IHHHH", 0x00010000, n, 64, 2, n * 16 - 64))
        off = 12 + 16 * n
        recs = bytearray()
        body = bytearray()
        for tag, tbl in tbls:
            recs += struct.pack(">4sIII", tag, 0, off, len(tbl))
            body += tbl
            pad = (-len(tbl)) & 3
            body += b"\x00" * pad
            off += len(tbl) + pad
        return bytes(hdr + recs + body)

    def run(mod, font_path):
        try:
            return (
                "ok",
                mod.TextFitter.best_fit_font_size(
                    "B", (23 * 12700, 10**9), 40, str(font_path)
                ),
            )
        except BaseException as exc:  # noqa: BLE001
            return ("err", type(exc).__name__)

    p_extra = tmp_path / "extra.ttf"
    p_extra.write_bytes(build_post_font(b"\x01C"))
    p_ctrl = tmp_path / "ctrl.ttf"
    p_ctrl.write_bytes(build_post_font(b""))

    want_extra = run(ptl, p_extra)
    want_ctrl = run(ptl, p_ctrl)
    assert want_extra != want_ctrl, (
        f"probe did not separate cases: {want_extra} vs {want_ctrl}"
    )
    assert run(tl, p_extra) == want_extra
    assert run(tl, p_ctrl) == want_ctrl


def test_t30b_174_image_no_panic_suite_covers_all_plugins():
    """T30b-174 (p30-R4, S248): image no-panic tests must cover EPS, AVIF, JP2, FITS, ICNS, FLI, SPIDER and pin R1-R3."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/image/tests.rs"),
        encoding="utf-8",
    ).read()
    for marker in ('b"%!PS"', 'b"ftyp"', "SIMPLE", 'b"icns"', "jP  "):
        assert marker in src, f"image/tests.rs no-panic suite omits {marker}"
    assert "structured_plugins_never_panic" in src, (
        "image/tests.rs lacks structured plugin no-panic tests"
    )


def test_t30b_175_jpeg_native_size_test_asserts_literal():
    """T30b-175 (p31-R5): native_size_reads_pixel_size_and_dpi_of_a_jpeg must assert probed literal EMU."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/image/scale.rs"),
        encoding="utf-8",
    ).read()
    start = src.index("fn native_size_reads_pixel_size_and_dpi_of_a_jpeg()")
    body = src[start:]
    assert "2_590_800" in body, (
        "test does not assert probed literal (2_590_800, 2_590_800)"
    )
    assert "emu_size((pw.into(), ph.into()), (dh, dv))" not in body, (
        "test still compares native_size circularly against emu_size"
    )


def test_t30b_176_ole_icon_test_does_not_self_compare():
    """T30b-176 (p39-R6): OLE icon test must verify pinned upstream hashes, not re-read its own file."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(  # noqa: SIM115
        os.path.join(repo, "crates/rusty-pptx-core/src/shapes/ole.rs"),
        encoding="utf-8",
    ).read()
    assert "std::fs::read" not in src, (
        "ole.rs still compares include_bytes! against std::fs::read of the same file"
    )
    assert "sha1_hex" in src, "ole.rs does not check pinned upstream SHA-1 hashes"


def test_t30b_177_jp2_pclr_palette_index_allocation():
    """T30b-177 (p30-R5): JP2 pclr must match Pillow's ImagePalette.getcolor byte-length allocation.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - npc=2 with 300 distinct entries -> (1, 1)
    - npc=6 with 130 distinct entries -> ValueError('cannot allocate more than 256 colors')
    """
    import struct

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    def make_jp2_pclr(ne: int, npc: int) -> bytes:
        def box(t: bytes, b: bytes) -> bytes:
            return struct.pack(">I4s", 8 + len(b), t) + b

        ihdr = box(b"ihdr", struct.pack(">IIHBBBB", 1, 1, 1, 7, 7, 0, 0))
        entries = b"".join(
            bytes([(i & 0xFF) if j == 0 else ((i >> 8) + j) & 0xFF for j in range(npc)])
            for i in range(ne)
        )
        pclr = box(b"pclr", struct.pack(">HB", ne, npc) + bytes([7] * npc) + entries)
        jp2h = box(b"jp2h", ihdr + pclr)
        ftyp = box(b"ftyp", b"jp2 \x00\x00\x00\x00jp2 ")
        return b"\x00\x00\x00\x0cjP  \r\n\x87\n" + ftyp + jp2h

    blob_npc2 = make_jp2_pclr(300, 2)
    assert PImage.from_blob(blob_npc2).size == (1, 1)
    assert RImage.from_blob(blob_npc2).size == (1, 1)

    blob_npc6 = make_jp2_pclr(130, 6)
    with pytest.raises(ValueError, match="cannot allocate more than 256 colors"):
        _ = PImage.from_blob(blob_npc6).size
    with pytest.raises(ValueError, match="cannot allocate more than 256 colors"):
        _ = RImage.from_blob(blob_npc6).size


def test_t30b_178_fli_zero_frames_rejected():
    """T30b-178 (p30-R6): FLI with n_frames == 0 must be rejected as UnidentifiedImageError.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    160-byte FLI header with magic 0xAF11, n_frames=0, size=(10, 10) -> UnidentifiedImageError.
    """
    import struct

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    fli = bytearray(160)
    struct.pack_into("<IHHHH", fli, 0, 160, 0xAF11, 0, 10, 10)
    blob = bytes(fli)
    with pytest.raises(OSError) as p_exc:
        _ = PImage.from_blob(blob).size
    assert type(p_exc.value).__name__ == "UnidentifiedImageError"
    with pytest.raises(OSError) as r_exc:
        _ = RImage.from_blob(blob).size
    assert type(r_exc.value).__name__ == "UnidentifiedImageError"


@needs_pillow_13
def test_t30b_179_eps_int_message_and_unpack_order():
    """T30b-179 (p30-R7): EPS int() errors format bytes (not bytearray) and unpack parses before counting.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - %ImageData: 1 2 x 4 -> ValueError("invalid literal for int() with base 10: b'x'")
    - %%BeginBinary: z -> ValueError("invalid literal for int() with base 10: b' z'")
    - %ImageData: x -> ValueError("invalid literal for int() with base 10: b'x'")
    - %ImageData: 1 2 -> ValueError("not enough values to unpack (expected 4, got 2)")
    """
    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    hdr = b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n%%EndComments\n\n"
    cases = [
        hdr + b"%ImageData: 1 2 x 4\n",
        hdr + b"%%BeginBinary: z\n",
        hdr + b"%ImageData: x\n",
        hdr + b"%ImageData: 1 2\n",
    ]
    for blob in cases:
        with pytest.raises(ValueError) as p_exc:
            _ = PImage.from_blob(blob).size
        with pytest.raises(ValueError) as r_exc:
            _ = RImage.from_blob(blob).size
        assert str(r_exc.value) == str(p_exc.value)


def test_t30b_180_eps_big_int_and_float_underscores():
    """T30b-180 (p30-R8): EPS keeps big-int digits for %ImageData/%%BoundingBox and allows float underscores.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - %%BoundingBox: 0 0 1_0 1_0 -> (10, 10)
    - %ImageData: 100000000000000000000000000000000000000000 1 8 1 -> DecompressionBombError with 42-digit count
    - %%BoundingBox: 0 0 1e40 1 -> DecompressionBombError with exact int(1e40) digits
    - %%BoundingBox: -1e40 0 1e40 1 -> DecompressionBombError with exact 2*int(1e40) digits
    """
    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    eps_underscore = b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 1_0 1_0\n%%EndComments\n"
    assert PImage.from_blob(eps_underscore).size == (10, 10)
    assert RImage.from_blob(eps_underscore).size == (10, 10)

    big42 = b"1" + b"0" * 41
    eps_imagedata = (
        b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n%%EndComments\n\n%ImageData: "
        + big42
        + b" 1 8 1\n"
    )
    eps_bbox_big = b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 1e40 1\n%%EndComments\n"
    eps_bbox_sub = b"%!PS-Adobe-3.0\n%%BoundingBox: -1e40 0 1e40 1\n%%EndComments\n"

    for blob in (eps_imagedata, eps_bbox_big, eps_bbox_sub):
        with pytest.raises(Exception) as p_exc:
            _ = PImage.from_blob(blob).size
        with pytest.raises(Exception) as r_exc:
            _ = RImage.from_blob(blob).size
        assert (
            type(r_exc.value).__name__
            == type(p_exc.value).__name__
            == "DecompressionBombError"
        )
        assert str(r_exc.value) == str(p_exc.value)


def test_t30b_181_ppm_pfm_scale_uses_py_float():
    """T30b-181 (p30-R9, S248): PFM scale must be parsed with Python float rules (allowing underscores).

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    Pf\\n1 1\\n1_0\\n -> PPM (1, 1).
    """
    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    blob = b"Pf\n1 1\n1_0\n"
    assert PImage.from_blob(blob).size == (1, 1)
    assert RImage.from_blob(blob).size == (1, 1)


def test_t30b_182_xpm_hex_arbitrary_length_and_underscore():
    """T30b-182 (p30-R10): py_int_hex must accept >32 hex digits and allow leading '_' only after 0x.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - XPM colour '#' + 40*'f' -> (1, 1)
    - XPM colour '#0x_123456' -> (1, 1)
    - XPM colour '#_123456' -> ValueError
    """
    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    def make_xpm(color: bytes) -> bytes:
        return b'/* XPM */\n"1 1 1 1",\n"a c ' + color + b'",\n"a"\n'

    for ok_color in (b"#" + b"f" * 40, b"#0x_123456"):
        blob = make_xpm(ok_color)
        assert PImage.from_blob(blob).size == (1, 1)
        assert RImage.from_blob(blob).size == (1, 1)

    bad_blob = make_xpm(b"#_123456")
    with pytest.raises(ValueError):
        _ = PImage.from_blob(bad_blob).size
    with pytest.raises(ValueError):
        _ = RImage.from_blob(bad_blob).size


def test_t30b_183_im_float_bomb_check():
    """T30b-183 (p30-R11): IM bomb check must multiply float sizes before truncation and match float repr.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - 200000000.5*1.5 -> DecompressionBombError('Image size (300000000.75 pixels) ...')
    - 200000000.0*1.0 -> DecompressionBombError('Image size (200000000.0 pixels) ...')
    - 178956970.5*1.0 -> DecompressionBombError('Image size (178956970.5 pixels) ...')
    - 1e20*1.0 -> DecompressionBombError('Image size (1e+20 pixels) ...')
    - 200000000.5*1.5*1 -> DecompressionBombError('Image size (300000000.75 pixels) ...')
    - 89478485.5*1 -> DecompressionBombWarning
    """
    import warnings

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    for blob in (
        b"Image size (x*y): 200000000.5*1.5\n\x1a",
        b"Image size (x*y): 200000000.0*1.0\n\x1a",
        b"Image size (x*y): 200000000*1\n\x1a",
        b"Image size (x*y): 178956970.5*1.0\n\x1a",
        b"Image size (x*y): 1e20*1.0\n\x1a",
        b"Image size (x*y): 200000000.5*1.5*1\n\x1a",
    ):
        with pytest.raises(Exception) as p_exc:
            _ = PImage.from_blob(blob).size
        with pytest.raises(Exception) as r_exc:
            _ = RImage.from_blob(blob).size
        assert (
            type(r_exc.value).__name__
            == type(p_exc.value).__name__
            == "DecompressionBombError"
        )
        assert str(r_exc.value) == str(p_exc.value)

    warn_blob = b"Image size (x*y): 89478485.5*1\n\x1a"
    with warnings.catch_warnings(record=True) as pw:
        warnings.simplefilter("always")
        _ = PImage.from_blob(warn_blob).size
    with warnings.catch_warnings(record=True) as rw:
        warnings.simplefilter("always")
        _ = RImage.from_blob(warn_blob).size
    assert any(type(w.message).__name__ == "DecompressionBombWarning" for w in pw)
    assert any(type(w.message).__name__ == "DecompressionBombWarning" for w in rw)


def test_t30b_185_ico_preserves_dib_bomb_warning():
    """T30b-185 (p30-R13): ICO must preserve DecompressionBombWarning from full-height DIB frame.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    ICO with a 10000x9000 DIB frame (halved to 10000x4500 = 45M < 89.4M limit) still emits
    DecompressionBombWarning because Pillow checks 10000*9000 = 90M > 89,478,485 before halving.
    """
    import struct
    import warnings

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    w, h = 10000, 9000
    stride = ((w + 31) // 32) * 4
    mask_bytes = stride * (h // 2)
    dib = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 1, 0, 0, 0, 0, 2, 0) + b"\x00" * 8
    res = dib + b"\x00" * mask_bytes
    ico_hdr = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack("<BBBBHHII", 0, 0, 2, 0, 1, 1, len(res), 6 + 16)
    blob = ico_hdr + entry + res

    with warnings.catch_warnings(record=True) as pw:
        warnings.simplefilter("always")
        assert PImage.from_blob(blob).size == (10000, 4500)
    with warnings.catch_warnings(record=True) as rw:
        warnings.simplefilter("always")
        assert RImage.from_blob(blob).size == (10000, 4500)

    assert any(type(w.message).__name__ == "DecompressionBombWarning" for w in pw)
    assert any(type(w.message).__name__ == "DecompressionBombWarning" for w in rw)


def test_t30b_187_tiff_accepts_swapped_magic_headers():
    """T30b-187 (p31-R1): TIFF, JPEG EXIF DPI, and MPO must accept II\\x00* and MM*\\x00 prefixes.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - Minimal 3x2 L TIFF with II\\x00* or MM*\\x00 opens as image/tiff (3, 2).
    - JPEG with APP1 EXIF using II\\x00* or MM*\\x00 and XResolution=300/1 inch gives dpi=(300, 300).
    - JPEG with APP2 MPF using II\\x00* or MM*\\x00 and 2 images is detected as MPO (ext raises ValueError).
    """
    import struct

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    def make_tiff(prefix: bytes, endian: str) -> bytes:
        entries = [
            (256, 3, 1, 3),
            (257, 3, 1, 2),
            (258, 3, 1, 8),
            (259, 3, 1, 1),
            (262, 3, 1, 1),
            (273, 4, 1, 8 + 2 + 12 * 8 + 4),
            (277, 3, 1, 1),
            (279, 4, 1, 6),
        ]
        ifh = prefix + struct.pack(f"{endian}I", 8)
        body = struct.pack(f"{endian}H", len(entries))
        for tag, typ, cnt, val in entries:
            if typ == 3:
                raw_val = struct.pack(f"{endian}H", val) + b"\x00\x00"
            else:
                raw_val = struct.pack(f"{endian}I", val)
            body += struct.pack(f"{endian}HHI", tag, typ, cnt) + raw_val
        body += struct.pack(f"{endian}I", 0) + b"\x00" * 6
        return ifh + body

    def make_jpeg_with_app(app_marker: bytes, payload: bytes) -> bytes:
        app_seg = app_marker + struct.pack(">H", len(payload) + 2) + payload
        sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, 2, 3, 1) + b"\x01\x11\x00"
        sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
        return b"\xff\xd8" + app_seg + sof0 + sos + b"\xff\xd9"

    def make_exif_dpi(prefix: bytes, endian: str) -> bytes:
        val_off = 8 + 2 + 12 * 2 + 4
        ifd = (
            prefix
            + struct.pack(f"{endian}I", 8)
            + struct.pack(f"{endian}H", 2)
            + struct.pack(f"{endian}HHII", 0x011A, 5, 1, val_off)
            + struct.pack(f"{endian}HHI", 0x0128, 3, 1)
            + struct.pack(f"{endian}H", 2)
            + b"\x00\x00"
            + struct.pack(f"{endian}I", 0)
            + struct.pack(f"{endian}II", 300, 1)
        )
        return b"Exif\x00\x00" + ifd

    def make_mpf(prefix: bytes, endian: str) -> bytes:
        val_off = 8 + 2 + 12 * 2 + 4
        mp_entries = struct.pack(f"{endian}IIII", 0, 100, 0, 0) * 2
        ifd = (
            prefix
            + struct.pack(f"{endian}I", 8)
            + struct.pack(f"{endian}H", 2)
            + struct.pack(f"{endian}HHII", 0xB001, 4, 1, 2)
            + struct.pack(f"{endian}HHII", 0xB002, 7, len(mp_entries), val_off)
            + struct.pack(f"{endian}I", 0)
            + mp_entries
        )
        return b"MPF\x00" + ifd

    for prefix, endian in ((b"II\x00*", "<"), (b"MM*\x00", ">")):
        tiff = make_tiff(prefix, endian)
        assert PImage.from_blob(tiff).size == (3, 2)
        assert RImage.from_blob(tiff).size == (3, 2)
        assert RImage.from_blob(tiff).content_type == "image/tiff"

        jpg_exif = make_jpeg_with_app(b"\xff\xe1", make_exif_dpi(prefix, endian))
        assert PImage.from_blob(jpg_exif).dpi == (300, 300)
        assert RImage.from_blob(jpg_exif).dpi == (300, 300)

        jpg_mpo = make_jpeg_with_app(b"\xff\xe2", make_mpf(prefix, endian))
        with pytest.raises(ValueError, match="MPO"):
            _ = PImage.from_blob(jpg_mpo).ext
        with pytest.raises(ValueError, match="MPO"):
            _ = RImage.from_blob(jpg_mpo).ext


@needs_pillow_13
def test_t30b_188_tiff_tag_shaping_and_comparisons():
    """T30b-188 (p31-R3): TIFF enum ASCII conversion, BYTE sequences, float spp, NaN order, float RowsPerStrip.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0) on minimal 3x2 L TIFF:
    - ASCII PhotometricInterpretation='BlackIsZero', Compression='Uncompressed',
      PlanarConfiguration='Contiguous', ResolutionUnit='inch' -> open with expected size/dpi.
    - FLOAT SamplesPerPixel=1.0 -> (3, 2).
    - BYTE x3 SampleFormat=b'\\x01\\x01\\x01' -> (3, 2); BYTE x1 b'\\x01' -> UnidentifiedImageError.
    - FLOAT SampleFormat (1.0, nan) -> (3, 2); (nan, 1.0) -> UnidentifiedImageError.
    - Planar FLOAT RowsPerStrip=2.0 with 2 strips -> UnidentifiedImageError (layer overflow);
      RowsPerStrip=1.0 with 2 strips -> (3, 2).
    - Planar BYTE ExtraSamples=b'\\x00\\x00' -> (3, 2).
    """
    import struct

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    def build_tiff(extra_tags: dict[int, tuple[int, int, bytes]]) -> bytes:
        tags = {
            256: (3, 1, struct.pack("<H", 3) + b"\x00\x00"),
            257: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
            258: (3, 1, struct.pack("<H", 8) + b"\x00\x00"),
            259: (3, 1, struct.pack("<H", 1) + b"\x00\x00"),
            262: (3, 1, struct.pack("<H", 1) + b"\x00\x00"),
            273: (4, 1, struct.pack("<I", 500)),
            277: (3, 1, struct.pack("<H", 1) + b"\x00\x00"),
            279: (4, 1, struct.pack("<I", 6)),
        }
        tags.update(extra_tags)
        items = sorted(tags.items())
        out_off = 8 + 2 + 12 * len(items) + 4
        out_data = bytearray()
        entries = bytearray()
        for tag, (typ, cnt, raw) in items:
            if len(raw) <= 4:
                field = raw.ljust(4, b"\x00")
            else:
                field = struct.pack("<I", out_off + len(out_data))
                out_data += raw
            entries += struct.pack("<HHI", tag, typ, cnt) + field
        blob = (
            b"II*\x00"
            + struct.pack("<I", 8)
            + struct.pack("<H", len(items))
            + entries
            + struct.pack("<I", 0)
            + out_data
        )
        return bytes(blob.ljust(510, b"\x00"))

    cases = [
        ("photo_ascii", {262: (2, 12, b"BlackIsZero\x00")}),
        ("comp_ascii", {259: (2, 13, b"Uncompressed\x00")}),
        ("planar_ascii", {284: (2, 11, b"Contiguous\x00")}),
        (
            "resunit_ascii",
            {
                282: (5, 1, struct.pack("<II", 300, 1)),
                283: (5, 1, struct.pack("<II", 300, 1)),
                296: (2, 5, b"inch\x00"),
            },
        ),
        ("spp_float", {277: (11, 1, struct.pack("<f", 1.0))}),
        ("sf_byte3", {339: (1, 3, b"\x01\x01\x01")}),
        ("sf_byte1", {339: (1, 1, b"\x01")}),
        ("sf_undef3", {339: (7, 3, b"\x01\x01\x01")}),
        ("sf_flt_1_nan", {339: (11, 2, struct.pack("<ff", 1.0, float("nan")))}),
        ("sf_flt_nan_1", {339: (11, 2, struct.pack("<ff", float("nan"), 1.0))}),
        (
            "planar_float_rps_overflow",
            {
                284: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
                278: (11, 1, struct.pack("<f", 2.0)),
                273: (4, 2, struct.pack("<II", 500, 500)),
            },
        ),
        (
            "planar_float_rps_ok",
            {
                284: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
                278: (11, 1, struct.pack("<f", 1.0)),
                273: (4, 2, struct.pack("<II", 500, 500)),
            },
        ),
        (
            "extra_byte2_planar",
            {
                284: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
                258: (3, 3, struct.pack("<HHH", 8, 8, 8)),
                277: (3, 1, struct.pack("<H", 3) + b"\x00\x00"),
                338: (1, 2, b"\x00\x00"),
            },
        ),
        (
            "extra_flt_0_nan_planar",
            {
                284: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
                258: (3, 3, struct.pack("<HHH", 8, 8, 8)),
                277: (3, 1, struct.pack("<H", 3) + b"\x00\x00"),
                338: (11, 2, struct.pack("<ff", 0.0, float("nan"))),
            },
        ),
        (
            "extra_flt_nan_0_planar",
            {
                284: (3, 1, struct.pack("<H", 2) + b"\x00\x00"),
                258: (3, 3, struct.pack("<HHH", 8, 8, 8)),
                277: (3, 1, struct.pack("<H", 3) + b"\x00\x00"),
                338: (11, 2, struct.pack("<ff", float("nan"), 0.0)),
            },
        ),
    ]

    def probe(cls, blob: bytes):
        try:
            im = cls.from_blob(blob)
            return ("ok", im.size, im.dpi)
        except Exception as exc:  # noqa: BLE001
            return ("err", type(exc).__name__)

    for name, extra in cases:
        blob = build_tiff(extra)
        assert probe(RImage, blob) == probe(PImage, blob), name


def test_t30b_189_png_safe_zlib_truncated_stream():
    """T30b-189 (p31-R4): PNG safe_zlib must return partial output on empty/truncated zlib streams.

    Oracle probe (python-pptx 1.0.2 + Pillow 13.0.0):
    - PNG with pHYs 300 dpi + compressed iTXt 'dpi' having empty or truncated zlib stream -> dpi=(72, 72)
    - PNG with pHYs 300 dpi + compressed iTXt 'dpi' having invalid zlib header -> dpi=(300, 300)
    - 1 MiB limit boundary (2**20-1, 2**20, 2**20+1) matches Pillow.
    """
    import struct
    import zlib

    from pptx.parts.image import Image as PImage
    from rusty_pptx.parts.image import Image as RImage

    def chunk(cid: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + cid
            + data
            + struct.pack(">I", zlib.crc32(cid + data) & 0xFFFFFFFF)
        )

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    phys = chunk(b"pHYs", struct.pack(">IIB", 11811, 11811, 1))
    idat = chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
    iend = chunk(b"IEND", b"")

    def png_with_itxt(zdata: bytes) -> bytes:
        itxt = chunk(b"iTXt", b"dpi\x00\x01\x00\x00\x00" + zdata)
        return b"\x89PNG\r\n\x1a\n" + ihdr + phys + itxt + idat + iend

    for zdata in (b"", b"\x78\x9c", zlib.compress(b"hello")[:-4]):
        blob = png_with_itxt(zdata)
        assert PImage.from_blob(blob).dpi == (72, 72)
        assert RImage.from_blob(blob).dpi == (72, 72)

    bad_blob = png_with_itxt(b"\x00\x00")
    assert PImage.from_blob(bad_blob).dpi == (300, 300)
    assert RImage.from_blob(bad_blob).dpi == (300, 300)

    def probe(cls, blob: bytes):
        try:
            return ("ok", cls.from_blob(blob).dpi)
        except Exception as exc:  # noqa: BLE001
            return ("err", type(exc).__name__, str(exc))

    for n in ((1 << 20) - 1, 1 << 20, (1 << 20) + 1):
        blob = png_with_itxt(zlib.compress(b"a" * n))
        assert probe(RImage, blob) == probe(PImage, blob), n
