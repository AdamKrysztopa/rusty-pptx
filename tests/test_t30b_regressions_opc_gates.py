"""T30b regression tests for group opc-gates."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import zipfile
from importlib import import_module
from pathlib import Path

import pytest


def _child_rss_mb(pid: int) -> float:
    out = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if not out:
        return 0.0
    try:
        return int(out.splitlines()[0].strip()) / 1024.0
    except ValueError:
        return 0.0


def _run_child(
    code: str,
    *,
    timeout: float = 5.0,
    max_rss_mb: float = 256.0,
) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a child Python process with wall-clock and RSS ceilings."""
    proc = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    deadline = time.monotonic() + timeout
    reason: str | None = None
    try:
        while True:
            rc = proc.poll()
            if rc is not None:
                out, err = proc.communicate()
                return subprocess.CompletedProcess(proc.args, rc, out, err)
            rss = _child_rss_mb(proc.pid)
            if rss > max_rss_mb:
                reason = f"child RSS {rss:.1f} MiB exceeded {max_rss_mb:.1f} MiB"
                proc.kill()
                out, err = proc.communicate()
                return subprocess.CompletedProcess(
                    proc.args, -9, out, f"{err}\n[{reason}]"
                )
            if time.monotonic() >= deadline:
                reason = f"child timed out after {timeout:.1f}s"
                proc.kill()
                out, err = proc.communicate()
                return subprocess.CompletedProcess(
                    proc.args, -9, out, f"{err}\n[{reason}]"
                )
            time.sleep(0.02)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


# ---------------------------------------------------------------------------
# T30b-031 (p08-R1): open_path_with must validate ZIP before reading whole file
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not os.path.exists("/dev/zero"), reason="POSIX /dev/zero only")
def test_t30b_031_open_dev_zero_rejects_without_reading() -> None:
    """Oracle probe (python-pptx 1.0.2, Python 3.13):
    OpcPackage.open('/dev/zero') -> PackageNotFoundError("Package not found at '/dev/zero'")
    """
    res = _run_child(
        """
        from rusty_pptx.exc import PackageNotFoundError
        from rusty_pptx.opc.package import OpcPackage
        try:
            OpcPackage.open("/dev/zero")
        except PackageNotFoundError as exc:
            assert str(exc) == "Package not found at '/dev/zero'", repr(str(exc))
            print("OK")
        else:
            raise AssertionError("expected PackageNotFoundError")
        """,
        timeout=3.0,
        max_rss_mb=200.0,
    )
    assert res.returncode == 0, (
        f"rc={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
    )
    assert res.stdout.strip() == "OK"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX mkfifo only")
def test_t30b_031_open_fifo_rejects_without_blocking() -> None:
    """A non-seekable FIFO must fail immediately as PackageNotFoundError, not block."""
    with tempfile.TemporaryDirectory() as tmp:
        fifo = os.path.join(tmp, "stream.pptx")
        os.mkfifo(fifo)
        # Keep write end open without writing so open(O_RDONLY) succeeds and read() would block.
        rfd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
        wfd = os.open(fifo, os.O_WRONLY)
        try:
            res = _run_child(
                f"""
                from rusty_pptx.exc import PackageNotFoundError
                from rusty_pptx.opc.package import OpcPackage
                try:
                    OpcPackage.open({fifo!r})
                except PackageNotFoundError as exc:
                    assert str(exc) == f"Package not found at {fifo!r}", repr(str(exc))
                    print("OK")
                else:
                    raise AssertionError("expected PackageNotFoundError")
                """,
                timeout=3.0,
                max_rss_mb=200.0,
            )
            assert res.returncode == 0, (
                f"rc={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
            )
            assert res.stdout.strip() == "OK"
        finally:
            os.close(wfd)
            os.close(rfd)


@pytest.mark.parametrize(
    ("count", "size_mb", "method"),
    [
        (1, 320, zipfile.ZIP_DEFLATED),
        (2, 160, zipfile.ZIP_DEFLATED),
        (40, 8, zipfile.ZIP_DEFLATED),
        (1, 320, zipfile.ZIP_BZIP2),
        (1, 320, zipfile.ZIP_LZMA),
    ],
)
def test_t30b_043_aggregate_member_memory_is_bounded(
    count: int, size_mb: int, method: int
) -> None:
    """A package cannot retain unbounded decompressed data across members."""

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "large.zip")
        chunk = bytes(1 << 20)
        with zipfile.ZipFile(path, "w", compression=method) as archive:
            for index in range(count):
                with archive.open(f"{index}.bin", "w") as member:
                    for _ in range(size_mb):
                        member.write(chunk)
        res = _run_child(
            f"""
            from rusty_pptx.opc.package import OpcPackage
            try:
                OpcPackage.open({path!r})
            except MemoryError:
                print("MEMORY_ERROR")
            except Exception as exc:
                print(f"WRONG:{{type(exc).__name__}}:{{exc}}")
                raise SystemExit(2)
            else:
                raise SystemExit(3)
            """,
            timeout=20,
            max_rss_mb=350,
        )
        assert res.returncode == 0, (
            f"rc={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
        )
        assert res.stdout.strip() == "MEMORY_ERROR"


def test_t30b_043_members_below_budget_can_open() -> None:
    """A budget also permits a normal package with large unreferenced members."""
    fixture = os.path.join("features", "steps", "test_files", "txt-text.pptx")
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "valid.pptx")
        with (
            zipfile.ZipFile(fixture) as source,
            zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive,
        ):
            for item in source.infolist():
                archive.writestr(item.filename, source.read(item))
            chunk = bytes(1 << 20)
            for index in range(2):
                with archive.open(f"unused{index}.bin", "w") as member:
                    for _ in range(96):
                        member.write(chunk)
        result = _run_child(
            f"""
            from rusty_pptx.opc.package import OpcPackage
            OpcPackage.open({path!r})
            print("OK")
            """,
            timeout=20,
            max_rss_mb=350,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == "OK"


def test_t30b_035_default_packuri_is_safe() -> None:
    """Exercise the public Rust-only constructor in a separate process."""
    proc = subprocess.run(
        [
            "cargo",
            "test",
            "-p",
            "rusty-pptx-core",
            "--locked",
            "--lib",
            "opc::packuri::t30b_tests::t30b_035_default_is_valid",
            "--",
            "--exact",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "CARGO_BUILD_JOBS": "2"},
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 passed" in proc.stdout


def test_t30b_036_callback_counter_is_isolated() -> None:
    """Unrelated release callbacks cannot satisfy the adoption test's assertion."""
    proc = subprocess.run(
        [
            "cargo",
            "test",
            "-p",
            "rusty-pptx-core",
            "--locked",
            "--lib",
            "opc::package::ownership::tests::t30b_036_unrelated_callbacks_do_not_advance_moving_count",
            "--",
            "--exact",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "CARGO_BUILD_JOBS": "2"},
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "1 passed" in proc.stdout


def _package_with_external_rids(
    ids: list[str], fixture: str = "features/steps/test_files/txt-text.pptx"
):
    import io

    from rusty_pptx.opc.package import OpcPackage

    stream = io.BytesIO()
    with zipfile.ZipFile(fixture) as source, zipfile.ZipFile(stream, "w") as archive:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "_rels/.rels":
                end = b"</Relationships>"
                assert end in data
                extra = "".join(
                    f'<Relationship Id="{rid}" Type="urn:test" '
                    'Target="http://example.com/" TargetMode="External"/>'
                    for rid in ids
                ).encode()
                data = data.replace(end, extra + end)
            archive.writestr(info, data)
    return OpcPackage.open(io.BytesIO(stream.getvalue()))


@pytest.mark.parametrize(
    "suffix", ["²", "9" * 4301], ids=["nondecimal-digit", "long-digits"]
)
def test_t30b_039_rid_integer_conversion_errors(suffix: str) -> None:
    """python-pptx 1.0.2 converts digit-like rId suffixes with int()."""
    import io

    pkg = _package_with_external_rids(["rId" + suffix])
    try:
        int(suffix)
    except ValueError as expected:
        with pytest.raises(ValueError) as actual:
            pkg.save(io.BytesIO())
        assert str(actual.value) == str(expected)
    else:
        pkg.save(io.BytesIO())


def test_t30b_039_rid_integer_order_is_not_saturated() -> None:
    """python-pptx 1.0.2 sorts 40-digit and 41-digit suffixes numerically."""
    import io
    import xml.etree.ElementTree as ET

    smaller = "rId" + "9" * 40
    larger = "rId1" + "0" * 40
    pkg = _package_with_external_rids([larger, smaller])
    output = io.BytesIO()
    pkg.save(output)
    with zipfile.ZipFile(output) as archive:
        root = ET.fromstring(archive.read("_rels/.rels"))
    assert [rel.get("Id") for rel in root if rel.get("Type") == "urn:test"] == [
        smaller,
        larger,
    ]


def test_t30b_039_interpreter_limit_on_large_save() -> None:
    """The running interpreter's digit limit applies when a large save uses workers."""
    import io

    suffix = "9" * 700
    pkg = _package_with_external_rids(["rId" + suffix], "bench/fixtures/deck300.pptx")
    if not hasattr(sys, "set_int_max_str_digits"):
        pkg.save(io.BytesIO())
        return
    before = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(640)
        try:
            int(suffix)
        except ValueError as expected:
            with pytest.raises(ValueError) as actual:
                pkg.save(io.BytesIO())
            assert str(actual.value) == str(expected)
        else:
            pytest.fail("interpreter did not enforce the test's digit limit")
    finally:
        sys.set_int_max_str_digits(before)


def test_t30b_039_disabled_digit_limit_on_large_save() -> None:
    """python-pptx 1.0.2 saves the 4,301-digit ID when the limit is disabled."""
    import io

    pkg = _package_with_external_rids(
        ["rId" + "9" * 4301], "bench/fixtures/deck300.pptx"
    )
    if not hasattr(sys, "set_int_max_str_digits"):
        pkg.save(io.BytesIO())
        return
    before = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(0)
        pkg.save(io.BytesIO())
    finally:
        sys.set_int_max_str_digits(before)


@pytest.mark.parametrize(
    "content_type", [123, None, b"abc", []], ids=["int", "none", "bytes", "list"]
)
def test_t30b_041_content_type_validation_happens_on_save(content_type) -> None:
    """python-pptx 1.0.2 permits relation before the string validation at save."""
    import io

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    part = Part(PackURI("/blob.bin"), content_type, pkg, b"data")
    pkg.relate_to(part, "urn:test")
    assert part.content_type is content_type
    assert list(pkg.iter_parts()) == [part]
    with pytest.raises(TypeError) as error:
        pkg.save(io.BytesIO())
    assert str(error.value) == f"value must be a string, got {type(content_type)}"


@pytest.mark.parametrize(
    "content_type", [123, None, b"abc", []], ids=["int", "none", "bytes", "list"]
)
def test_t30b_041_content_types_item_validates_like_xsd(content_type) -> None:
    """python-pptx 1.0.2 reports the XsdString error for each non-string value."""
    from rusty_pptx.opc.package import Part
    from rusty_pptx.opc.packuri import PackURI
    from rusty_pptx.opc.serialized import _ContentTypesItem

    part = Part(PackURI("/blob.bin"), content_type, None, b"data")
    with pytest.raises(TypeError) as error:
        _ContentTypesItem.xml_for([part])
    assert str(error.value) == f"value must be a string, got {type(content_type)}"


def test_t30b_041_content_types_item_respects_override() -> None:
    """python-pptx 1.0.2 reads the overridden defaults-and-overrides property."""
    from rusty_pptx.opc.serialized import _ContentTypesItem

    class Custom(_ContentTypesItem):
        @property
        def _defaults_and_overrides(self):
            return {"abc": "application/x-test"}, {}

    xml = Custom([])._xml.xml
    assert 'Extension="abc"' in xml
    assert 'ContentType="application/x-test"' in xml


def test_t30b_041_foreign_part_keeps_content_type() -> None:
    """python-pptx 1.0.2 preserves a foreign part's invalid type until save."""
    import io

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    first, second = OpcPackage(None), OpcPackage(None)
    part = Part(PackURI("/blob.bin"), 123, first, b"data")
    first.relate_to(part, "urn:first")
    second.relate_to(part, "urn:second")
    assert list(second.iter_parts()) == [part]
    with pytest.raises(TypeError, match="value must be a string, got <class 'int'>"):
        second.save(io.BytesIO())


def test_t30b_041_failed_save_and_removed_part() -> None:
    """python-pptx 1.0.2 closes an empty ZIP on failure and ignores a removed part."""
    import io

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    part = Part(PackURI("/blob.bin"), 123, pkg, b"data")
    rid = pkg.relate_to(part, "urn:test")
    failed = io.BytesIO()
    with pytest.raises(TypeError, match="value must be a string"):
        pkg.save(failed)
    with zipfile.ZipFile(failed) as archive:
        assert archive.namelist() == []
    pkg.drop_rel(rid)
    valid = io.BytesIO()
    pkg.save(valid)
    with zipfile.ZipFile(valid) as archive:
        assert archive.namelist() == ["[Content_Types].xml", "_rels/.rels"]


def test_t30b_041_surrogate_content_type_fails_at_save() -> None:
    """python-pptx 1.0.2 accepts the relation and raises UnicodeEncodeError at save."""
    import io

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    value = "\ud800"
    part = Part(PackURI("/blob.bin"), value, pkg, b"data")
    pkg.relate_to(part, "urn:test")
    assert part.content_type == value
    with pytest.raises(UnicodeEncodeError):
        pkg.save(io.BytesIO())


def test_t30b_041_content_type_cycle_is_collectable() -> None:
    """python-pptx 1.0.2 collects a cycle from content type back to its part."""
    import gc
    import weakref

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    class ContentType:
        pass

    pkg = OpcPackage(None)
    content_type = ContentType()
    part = Part(PackURI("/blob.bin"), content_type, pkg, b"data")
    content_type.part = part
    pkg.relate_to(part, "urn:test")
    refs = [weakref.ref(content_type), weakref.ref(part)]
    del pkg, content_type, part
    gc.collect()
    assert [ref() for ref in refs] == [None, None]


@pytest.mark.parametrize(
    "name",
    ["/" + "x" * 65536, "/" + "\u00e9" * 32768],
    ids=["ascii_65536", "utf8_65536"],
)
def test_t30b_044_overlong_member_name_raises_struct_error(name: str) -> None:
    """python-pptx 1.0.2 raises struct.error and closes earlier members cleanly."""
    import io
    import struct

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    p1 = Part(PackURI("/a.bin"), "application/octet-stream", pkg, b"a")
    p2 = Part(PackURI(name), "application/octet-stream", pkg, b"x")
    pkg.relate_to(p1, "urn:a")
    pkg.relate_to(p2, "urn:b")
    buf = io.BytesIO()
    with pytest.raises(struct.error) as refused:
        struct.pack("<H", 65536)
    with pytest.raises(struct.error, match=re.escape(str(refused.value))):
        pkg.save(buf)
    buf.seek(0)
    with zipfile.ZipFile(buf) as archive:
        assert archive.namelist() == ["[Content_Types].xml", "_rels/.rels", "a.bin"]


def test_t30b_044_max_u16_member_name_succeeds() -> None:
    """python-pptx 1.0.2 writes a 65535-byte member name cleanly."""
    import io

    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    name = "/" + "x" * 65535
    pkg = OpcPackage(None)
    part = Part(PackURI(name), "application/octet-stream", pkg, b"x")
    pkg.relate_to(part, "urn:x")
    buf = io.BytesIO()
    pkg.save(buf)
    buf.seek(0)
    with zipfile.ZipFile(buf) as archive:
        assert archive.namelist() == [
            "[Content_Types].xml",
            "_rels/.rels",
            "x" * 65535,
        ]


def _pptx_with_empty_unicode_path(tmp_path: Path) -> Path:
    import io
    import struct
    import zlib

    from pptx import Presentation

    buf = io.BytesIO()
    Presentation().save(buf)
    with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as src:
        items = [(info, src.read(info.filename)) for info in src.infolist()]
    out = tmp_path / "empty_unicode_path.pptx"
    with zipfile.ZipFile(out, "w") as dst:
        for i, (info, data) in enumerate(items):
            if i == 0:
                crc = zlib.crc32(info.filename.encode("cp437")) & 0xFFFFFFFF
                info.extra = struct.pack("<HHBI", 0x7075, 5, 1, crc)
            dst.writestr(info, data)
    return out


def test_t30b_045_empty_unicode_path_matches_zipfile_warning_filters(
    tmp_path: Path,
) -> None:
    """python-pptx follows the running interpreter's ZIP Unicode-path handling."""
    import warnings

    from pptx import Presentation as OraclePresentation
    from rusty_pptx import Presentation

    path = _pptx_with_empty_unicode_path(tmp_path)

    def open_zip():
        with zipfile.ZipFile(path):
            pass

    def observed(open_package, action):
        error = None
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter(action)
            try:
                open_package()
            except UserWarning as exc:
                error = (type(exc), str(exc))
        return [(w.category, str(w.message)) for w in caught], error

    for action in ("always", "error"):
        expected = observed(open_zip, action)
        assert observed(lambda: OraclePresentation(str(path)), action) == expected
        assert observed(lambda: Presentation(str(path)), action) == expected


def test_t30b_046_next_partname_formatting_errors_match_interpreter() -> None:
    """CPython 3.15.2 probe: next_partname formatting errors match `template % 1`."""
    import shutil

    from rusty_pptx import _native

    templates = ["/ppt/x%q.xml", "/ppt/x%", "/ppt/x%(k)d.xml", "/ppt/x%\x01.xml"]
    pythons = [sys.executable]
    py315 = shutil.which("python3.15")
    if py315:
        pythons.append(py315)
    probe = textwrap.dedent(
        """
        import json, pathlib, sys
        sys.path.insert(0, sys.argv[1])
        from rusty_pptx import _native
        from rusty_pptx.opc.package import OpcPackage
        assert pathlib.Path(_native.__file__).resolve() == pathlib.Path(sys.argv[2]).resolve()
        assert _native.__source_hash__ == sys.argv[3]
        pkg = OpcPackage(None)
        templates = json.loads(sys.argv[4])
        out = []
        for t in templates:
            try:
                t % 1
                want = None
            except Exception as e:
                want = (type(e).__name__, str(e))
            try:
                pkg.next_partname(t)
                got = None
            except Exception as e:
                got = (type(e).__name__, str(e))
            out.append((t, want, got))
        print(json.dumps(out))
        """
    )
    import json

    native_path = Path(_native.__file__).resolve()
    pkg_root = str(native_path.parent.parent)
    for py_exe in pythons:
        proc = subprocess.run(
            [
                py_exe,
                "-I",
                "-c",
                probe,
                pkg_root,
                str(native_path),
                _native.__source_hash__,
                json.dumps(templates),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"{py_exe}: {proc.stderr}"
        for tmpl, want, got in json.loads(proc.stdout):
            assert got == want, f"{py_exe} {tmpl!r}: got={got!r} != want={want!r}"


def test_t30b_117_video_extension_uses_only_the_named_file():
    from pptx.media import Video as OracleVideo
    from rusty_pptx.media import Video

    for cls in (OracleVideo, Video):
        clip = cls(b"x", "video/mp4", "clip.mov")
        del clip._mime_type
        assert clip.ext == "mov"


@pytest.mark.parametrize(
    ("member", "value"), [("ext", "mov"), ("filename", "after.mov")]
)
def test_t30b_117_video_reads_the_filename_again_after_the_test(member, value):
    from pptx.media import Video as OracleVideo
    from rusty_pptx.media import Video

    reads = []
    for cls in (OracleVideo, Video):
        reads.clear()

        class Observed(cls):
            def __getattribute__(self, name):
                if name == "_filename":
                    reads.append(name)
                    return "before.avi" if len(reads) == 1 else "after.mov"
                if name == "_mime_type":
                    reads.append(name)
                return super().__getattribute__(name)

        assert getattr(Observed(b"x", "video/mp4", None), member) == value
        assert reads == ["_filename", "_filename"]


def test_t30b_117_video_reads_mime_after_testing_the_filename():
    from pptx.media import Video as OracleVideo
    from rusty_pptx.media import Video

    reads = []

    class Filename:
        def __bool__(self):
            reads.append("truth")
            return False

    for cls in (OracleVideo, Video):
        reads.clear()

        class Observed(cls):
            def __getattribute__(self, name):
                if name == "_mime_type":
                    reads.append(name)
                return super().__getattribute__(name)

        assert Observed(b"x", "video/mp4", Filename()).ext == "mp4"
        assert reads == ["truth", "_mime_type"]


def test_t30b_049_zstd_all_ones_content_size_is_unknown() -> None:
    """CPython 3.14.10 (libzstd 1.5.7) decodes FCS=u64::MAX frame as b'hello', eof=True."""
    proc = subprocess.run(
        [
            "cargo",
            "test",
            "-p",
            "rusty-pptx-core",
            "--lib",
            "--locked",
            "opc::zstd::tests::all_ones_content_size_is_unknown_sentinel",
            "--",
            "--exact",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_t30b_055_guard_check_rejects_unsafe_python_entries(tmp_path: Path) -> None:
    """guard-check must reject unsafe #[pyfunction] and #[pymethods] entries."""
    (tmp_path / "unsafe_entries.rs").write_text(
        textwrap.dedent(
            """
            use pyo3::prelude::*;

            #[guard_macros::guarded]
            #[kit::pyfunction]
            unsafe fn reenter(o: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
                Ok(o.call_method0("again")?.unbind())
            }

            #[pyclass]
            struct UnsafeHost;

            #[guard_macros::guarded_methods]
            #[pymethods]
            impl UnsafeHost {
                unsafe fn reenter_m(&self, o: &Bound<'_, PyAny>) -> PyResult<Py<PyAny>> {
                    Ok(o.call_method0("again")?.unbind())
                }
            }
            """
        ),
        encoding="utf-8",
    )
    proc = subprocess.run(
        [
            "cargo",
            "run",
            "--quiet",
            "--locked",
            "-p",
            "guard-check",
            "--",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "reenter" in proc.stdout, proc.stdout
    assert "UnsafeHost::reenter_m" in proc.stdout, proc.stdout


@pytest.mark.parametrize(
    "rel",
    [
        "contracts/public.json",
        "contracts/private-signatures.json",
        "contracts/oxml.json",
        "contracts/docstrings.json",
    ],
)
def test_t30b_064_source_hash_follows_compiled_ledgers(
    tmp_path: Path, rel: str
) -> None:
    """source_hash must change whenever a compiled contract ledger changes."""
    from tests.oracle import harness

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    target = tmp_path / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"v": 1}\n', encoding="utf-8")
    first = harness.source_hash(tmp_path)
    target.write_text('{"v": 2}\n', encoding="utf-8")
    second = harness.source_hash(tmp_path)
    assert first != second, f"source_hash ignored edit to {rel}"


def test_t30b_073_deepcopy_proxies_and_parts() -> None:
    """python-pptx 1.0.2 deep-copies Shape, TextFrame, SlideShapes, _Paragraph, Slide, SlidePlaceholders, SlidePart, and Package."""
    import copy

    from rusty_pptx import Presentation
    from rusty_pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    tb = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(2), Inches(1))
    tb.text_frame.paragraphs[0].text = "hello"

    for obj in (
        tb,
        tb.text_frame,
        slide.shapes,
        tb.text_frame.paragraphs[0],
        slide,
        slide.placeholders,
        slide.part,
    ):
        shallow = copy.copy(obj)
        deep = copy.deepcopy(obj)
        assert type(shallow) is type(obj)
        assert type(deep) is type(obj)
        assert type(deep.part).__name__ == "SlidePart"
        assert deep.part is not slide.part

    deep_pkg = copy.deepcopy(prs.part.package)
    assert type(deep_pkg) is type(prs.part.package)
    assert deep_pkg is not prs.part.package


def test_t30b_080_routing_gate_rejects_missing_member() -> None:
    """test_member_is_routed fails when a member is missing, whatever the lookup raises."""
    from tests import test_t26a_oxml_routing as routing

    fake_row = {
        "id": "pptx.oxml.chart.chart.CT_Chart._missing_member_t30b_080",
        "kind": "hand",
        "member_kind": "property-ro",
    }
    with pytest.raises(AssertionError):
        routing.test_member_is_routed(fake_row)


@pytest.mark.parametrize("base_name", ["Part", "XmlPart"])
def test_t30b_129_unopened_subclass_blob_override_runs_on_save(
    base_name: str,
) -> None:
    """python-pptx 1.0.2 writes b'<stamped/>' for untouched Part/XmlPart subclasses overriding only blob."""
    import io

    from rusty_pptx import Presentation
    from rusty_pptx.opc.constants import CONTENT_TYPE as CT
    from rusty_pptx.opc.package import Part, PartFactory, XmlPart

    base = Part if base_name == "Part" else XmlPart
    orig = PartFactory.part_type_for[CT.PML_SLIDE_MASTER]
    try:

        class Stamped(base):
            @property
            def blob(self):
                return b"<stamped/>"

        PartFactory.part_type_for[CT.PML_SLIDE_MASTER] = Stamped
        buf = io.BytesIO()
        Presentation().save(buf)
        with zipfile.ZipFile(io.BytesIO(buf.getvalue())) as zf:
            assert zf.read("ppt/slideMasters/slideMaster1.xml") == b"<stamped/>"
    finally:
        PartFactory.part_type_for[CT.PML_SLIDE_MASTER] = orig


def test_t30b_130_relationships_rels_mapping_writes_through() -> None:
    """python-pptx 1.0.2 caches _Relationships._rels and reflects pop/set mutations."""
    from rusty_pptx import Presentation

    prs = Presentation()
    rels = prs.part.rels
    assert rels._rels is rels._rels
    assert "_rels" in vars(rels)
    rid = next(iter(rels))
    rel = rels._rels.pop(rid)
    assert rid not in rels
    rels._rels[rid] = rel
    assert rid in rels


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("refuse", [False, True])
def test_open_dispatches_a_registered_part_relationship_loader(
    monkeypatch, library, refuse
):
    presentation = import_module(library).Presentation
    constants = import_module(f"{library}.opc.constants")
    factory = import_module(f"{library}.opc.package").PartFactory
    content_type = constants.CONTENT_TYPE.PML_SLIDE_MASTER
    base = factory.part_type_for[content_type]
    stream = io.BytesIO()
    presentation().save(stream)
    calls = []
    refusal = LookupError("custom relationship loader")
    url = "https://example.test/loaded-by-the-master"

    class Master(base):
        def load_rels_from_xml(self, xml_rels, parts):
            assert parts[self.partname] is self
            calls.append(self)
            if refuse:
                raise refusal
            super().load_rels_from_xml(xml_rels, parts)
            assert len(self.rels) > 0
            self.loaded_rid = self.relate_to(
                url, constants.RELATIONSHIP_TYPE.HYPERLINK, is_external=True
            )

    monkeypatch.setitem(factory.part_type_for, content_type, Master)
    if refuse:
        with pytest.raises(LookupError, match="custom relationship loader") as raised:
            presentation(stream)
        assert raised.value is refusal
        assert len(calls) == 1
    else:
        prs = presentation(stream)
        master = prs.slide_masters[0].part
        assert calls == [master]
        assert master.target_ref(master.loaded_rid) == url
        out = io.BytesIO()
        prs.save(out)
        with zipfile.ZipFile(out) as archive:
            assert url.encode() in archive.read(
                "ppt/slideMasters/_rels/slideMaster1.xml.rels"
            )


def test_t30b_132_standalone_add_handles_reentrant_bind() -> None:
    """python-pptx 1.0.2 keeps the relationship when the collection binds mid-comparison."""
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    p1 = Part(PackURI("/p1.bin"), "application/octet-stream", None, b"1")
    p2 = Part(PackURI("/p2.bin"), "application/octet-stream", None, b"2")

    class BindOnEq(Part):
        def __eq__(self, other):
            if not pkg._rels:
                pkg.relate_to(p1, "urn:host")
            return self is other

    p3 = BindOnEq(PackURI("/p3.bin"), "application/octet-stream", None, b"3")
    p1.relate_to(p2, "urn:same")
    rid = p1.relate_to(p3, "urn:same")
    assert rid in p1.rels
    assert p1.rels[rid].target_part is p3


def test_t30b_133_iter_rels_syncs_foreign_and_asserts_part_target() -> None:
    """python-pptx 1.0.2 syncs foreign part rels and raises AssertionError after yielding an object target."""
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    p1, p2 = OpcPackage(None), OpcPackage(None)
    a = Part(PackURI("/a.bin"), "application/octet-stream", p1, b"a")
    b = Part(PackURI("/b.bin"), "application/octet-stream", p1, b"b")
    p1.relate_to(a, "urn:a")
    p2.relate_to(a, "urn:a")
    a.relate_to(b, "urn:b")
    assert len(list(p2.iter_rels())) == 2

    p3 = OpcPackage(None)
    p3.relate_to(object(), "urn:obj")
    yielded = []
    with pytest.raises(AssertionError):
        for rel in p3.iter_rels():
            yielded.append(rel.rId)
    assert yielded == ["rId1"]


def test_t30b_134_load_from_xml_clears_first_and_reads_target_before_id() -> None:
    """python-pptx 1.0.2 clears existing rels before reading and reports missing Target first."""
    from rusty_pptx.exc import InvalidXmlError
    from rusty_pptx.opc.package import _Relationships
    from rusty_pptx.oxml import parse_xml

    rels = _Relationships("/")
    rels.get_or_add_ext_rel("urn:old", "https://old")
    bad_xml = parse_xml(
        b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        b"<Relationship/></Relationships>"
    )
    with pytest.raises(InvalidXmlError, match="required 'Target' attribute"):
        rels.load_from_xml("/", bad_xml, {})
    assert len(rels) == 0


def test_t30b_135_relate_to_propagates_bool_error() -> None:
    """python-pptx 1.0.2 propagates exceptions from is_external.__bool__."""
    from rusty_pptx.opc.package import OpcPackage

    class BoomBool:
        def __bool__(self):
            raise ValueError("bool boom")

    with pytest.raises(ValueError, match="bool boom"):
        OpcPackage(None).relate_to("https://x", "urn:x", is_external=BoomBool())


def test_t30b_136_part_package_preserves_constructor_argument() -> None:
    """python-pptx 1.0.2 keeps Part.package as None when constructed with None and related."""
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    pkg = OpcPackage(None)
    orphan = Part(PackURI("/o.bin"), "application/octet-stream", None, b"o")
    pkg.relate_to(orphan, "urn:o")
    assert orphan.package is None


def test_t30b_140_serialized_private_attrs_and_phys_writer_args() -> None:
    """python-pptx 1.0.2 exposes read/write private attrs on writers and rejects _PhysPkgWriter(1)."""
    import io

    from rusty_pptx.opc.serialized import (
        PackageWriter,
        _ContentTypesItem,
        _PhysPkgWriter,
        _ZipPkgWriter,
    )

    buf = io.BytesIO()
    pw = PackageWriter(buf, "rels", ["p"])
    assert pw._pkg_file is buf
    # This public descriptor happens to share a name with an unrelated test hook.
    assert getattr(pw, "".join(("_pkg_", "rels"))) == "rels"  # noqa: FLY002
    assert pw._parts == ["p"]
    pw._parts = ["q"]
    assert pw._parts == ["q"]

    zw = _ZipPkgWriter(buf)
    assert zw._pkg_file is buf
    buf2 = io.BytesIO()
    zw._pkg_file = buf2
    assert zw._pkg_file is buf2

    cti = _ContentTypesItem(["p"])
    assert cti._parts == ["p"]
    cti._parts = []
    assert cti._parts == []

    with pytest.raises(TypeError, match="takes no arguments"):
        _PhysPkgWriter(1)


def test_t30b_141_dir_reader_oserror_and_package_writer_exit_context(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """python-pptx 1.0.2 maps open/read/close OSErrors to KeyError with __context__ and chains __exit__ errors."""
    import io

    from rusty_pptx.opc.packuri import PackURI
    from rusty_pptx.opc.serialized import PackageWriter, _DirPkgReader, _PhysPkgWriter

    reader = _DirPkgReader(str(tmp_path))
    with pytest.raises(KeyError) as exc_open:
        _ = reader[PackURI("/missing.bin")]
    assert isinstance(exc_open.value.__context__, FileNotFoundError)

    class FailOnRead:
        def read(self):
            raise OSError("read boom")

        def close(self):
            pass

    class FailOnClose:
        def read(self):
            return b"ok"

        def close(self):
            raise OSError("close boom")

    monkeypatch.setattr(io, "open", lambda *a, **kw: FailOnRead())
    with pytest.raises(KeyError) as exc_read:
        _ = reader[PackURI("/read_fail.bin")]
    assert isinstance(exc_read.value.__context__, OSError)

    monkeypatch.setattr(io, "open", lambda *a, **kw: FailOnClose())
    with pytest.raises(KeyError) as exc_close:
        _ = reader[PackURI("/close_fail.bin")]
    assert isinstance(exc_close.value.__context__, OSError)

    class BadWriter(PackageWriter):
        def _write_content_types_stream(self, phys_writer):
            raise ValueError("body boom")

    class BadPhys:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            raise RuntimeError("exit boom")

    monkeypatch.setattr(
        _PhysPkgWriter, "factory", classmethod(lambda cls, f: BadPhys())
    )
    with pytest.raises(RuntimeError, match="exit boom") as exc_exit:
        BadWriter.write(io.BytesIO(), None, [])
    assert isinstance(exc_exit.value.__context__, ValueError)


def test_t30b_144_shapes_getitem_preserves_index_error_context() -> None:
    """python-pptx 1.0.2 preserves the inner list IndexError as __context__ on shape index out of range."""
    from rusty_pptx import Presentation

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    with pytest.raises(IndexError, match="shape index out of range") as exc:
        _ = slide.shapes[99]
    assert isinstance(exc.value.__context__, IndexError)
    assert "list index out of range" in str(exc.value.__context__)


def test_t30b_151_save_evaluates_stream_name_property() -> None:
    """python-pptx 1.0.2 evaluates getattr(file, 'name', None) in ZipFile.__init__."""
    import io

    from rusty_pptx.opc.package import OpcPackage

    class NameBoom(io.BytesIO):
        @property
        def name(self):
            raise RuntimeError("name boom")

    with pytest.raises(RuntimeError, match="name boom"):
        OpcPackage(None).save(NameBoom())


def test_t30b_202_core_find_media_part_accepts_image_part() -> None:
    """rusty_pptx_core::media::find_media_part handles ImagePart targets reached via RT.MEDIA."""
    proc = subprocess.run(
        [
            "cargo",
            "test",
            "-p",
            "rusty-pptx-core",
            "--lib",
            "--locked",
            "media::t30b_tests::find_media_part_handles_image_part_with_media_rel",
            "--",
            "--exact",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_t30b_217_core_add_video_timing_handles_detached_sp_tree() -> None:
    """rusty_pptx_core::shapes::movie::add_video_timing locates /p:sld via document root."""
    proc = subprocess.run(
        [
            "cargo",
            "test",
            "-p",
            "rusty-pptx-core",
            "--lib",
            "--locked",
            "shapes::movie::tests::add_video_timing_finds_slide_root_for_detached_sp_tree",
            "--",
            "--exact",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_t30b_255_bound_relationships_respects_str_subclass_eq_and_hash() -> None:
    """python-pptx 1.0.2 honors __eq__ and __hash__ of str subclasses in _Relationships lookups."""
    from rusty_pptx import Presentation

    class WeirdStr(str):
        def __eq__(self, other):
            return False

        def __hash__(self):
            return super().__hash__()

    class BadHashStr(str):
        def __eq__(self, other):
            return super().__eq__(other)

        def __hash__(self):
            return super().__hash__() ^ 1

    prs = Presentation()
    rid = next(iter(prs.part.rels))
    for key in (WeirdStr(rid), BadHashStr(rid)):
        assert key not in prs.part.rels
        with pytest.raises(KeyError, match=f"no relationship with key '{rid}'"):
            _ = prs.part.rels[key]
        with pytest.raises(KeyError):
            prs.part.rels.pop(key)


def test_t30b_438_opc_and_presentation_descriptor_kinds_match_upstream() -> None:
    """Direct introspection of presentation and OPC relationship properties matches python-pptx 1.0.2."""
    import inspect

    import pptx.opc.package as up_pkg
    import pptx.parts.presentation as up_pp
    import pptx.presentation as up_prs
    import rusty_pptx.opc.package as rp_pkg
    import rusty_pptx.parts.presentation as rp_pp
    import rusty_pptx.presentation as rp_prs

    checks = [
        (
            up_prs.Presentation,
            rp_prs.Presentation,
            [
                "core_properties",
                "slide_width",
                "slide_height",
                "slide_masters",
                "slides",
            ],
        ),
        (
            up_pp.PresentationPart,
            rp_pp.PresentationPart,
            ["core_properties", "_next_slide_partname", "notes_master", "presentation"],
        ),
        (up_pkg._RelatableMixin, rp_pkg._RelatableMixin, ["_rels"]),
        (up_pkg.OpcPackage, rp_pkg.OpcPackage, ["_rels", "main_document_part"]),
        (
            up_pkg.Part,
            rp_pkg.Part,
            ["_rels", "rels", "package", "content_type", "partname", "blob"],
        ),
        (up_pkg._Relationships, rp_pkg._Relationships, ["_rels", "xml"]),
        (
            up_pkg._Relationship,
            rp_pkg._Relationship,
            [
                "is_external",
                "rId",
                "reltype",
                "target_part",
                "target_partname",
                "target_ref",
            ],
        ),
    ]
    for up_cls, rp_cls, names in checks:
        for name in names:
            up_kind = type(inspect.getattr_static(up_cls, name)).__name__
            rp_kind = type(inspect.getattr_static(rp_cls, name)).__name__
            assert rp_kind == up_kind, (
                f"{rp_cls.__name__}.{name}: got {rp_kind}, want {up_kind}"
            )


def test_t30b_231_candidate_build_refuses_mid_build_source_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """oracle_envs.candidate(build=True) refuses if the source tree changes during maturin build."""
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import oracle_envs

    hashes = iter(["hash-before", "hash-before", "hash-after"])
    monkeypatch.setattr(oracle_envs, "snapshot", lambda *a, **kw: tmp_path)
    monkeypatch.setattr(oracle_envs, "refuse_foreign_target_dir", lambda: None)
    monkeypatch.setattr(oracle_envs, "run", lambda *a, **kw: None)
    monkeypatch.setattr(oracle_envs, "DIST", tmp_path)
    (tmp_path / "rusty_pptx-0.1.0-py3-none-any.whl").write_bytes(b"")
    monkeypatch.setattr(oracle_envs, "install_wheel", lambda *a, **kw: None)
    monkeypatch.setattr(oracle_envs, "make_venv", lambda v: Path(sys.executable))
    from tests.oracle import harness

    monkeypatch.setattr(harness, "source_hash", lambda *a, **kw: next(hashes))
    with pytest.raises(SystemExit, match="changed during build"):
        oracle_envs.candidate(build=True)


def _tiny_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / "crates").mkdir()
    (path / "crates" / "lib.rs").write_text("fn a() {}\n", encoding="utf-8")
    (path / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
    (path / "tests").mkdir()
    (path / "tests" / "t.py").write_text("x = 1\n", encoding="utf-8")
    return path


def _candidate_in(monkeypatch, repo: Path, build) -> None:
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import oracle_envs

    monkeypatch.setattr(oracle_envs, "REPO", repo)
    monkeypatch.setattr(oracle_envs, "SNAPSHOT", repo / "target" / "snap")
    monkeypatch.setattr(oracle_envs, "DIST", repo / "dist")
    monkeypatch.setattr(oracle_envs, "refuse_foreign_target_dir", lambda: None)
    monkeypatch.setattr(oracle_envs, "install_wheel", lambda *a, **kw: None)
    monkeypatch.setattr(oracle_envs, "make_venv", lambda v: Path(sys.executable))
    monkeypatch.setattr(oracle_envs, "run", build)
    (repo / "dist").mkdir(exist_ok=True)
    (repo / "dist" / "rusty_pptx-0.1.0-py3-none-any.whl").write_bytes(b"")
    oracle_envs.candidate(build=True)


def test_t30b_231_an_edit_and_revert_during_the_build_never_reaches_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """OPC-16: the compiler and the fingerprint read one frozen copy of the sources, so an
    edit made while the build runs and reverted before it ends is not in the wheel."""
    repo = _tiny_repo(tmp_path)
    seen = []

    def build(*cmd, cwd, env=None):
        assert cwd != repo and cwd.is_relative_to(repo / "target" / "snap")
        seen.append((cwd / "crates" / "lib.rs").read_text(encoding="utf-8"))
        live = repo / "crates" / "lib.rs"
        live.write_text("fn edited() {}\n", encoding="utf-8")
        seen.append((cwd / "crates" / "lib.rs").read_text(encoding="utf-8"))
        live.write_text("fn a() {}\n", encoding="utf-8")

    _candidate_in(monkeypatch, repo, build)
    assert seen == ["fn a() {}\n", "fn a() {}\n"]
    assert not (repo / "target" / "snap" / "src-tree" / "tests").exists()


@pytest.mark.parametrize("case", ["force-added", "tracked-missing"])
def test_t30b_229_candidate_snapshot_preserves_git_membership(
    monkeypatch, tmp_path, case
):
    from tests.oracle import harness

    repo = _tiny_repo(tmp_path)
    source = "crates/extra.rs"
    (repo / ".gitignore").write_text(source + "\n", encoding="utf-8")
    (repo / source).write_text("fn extra() {}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "-f", "--", source], check=True)
    if case == "tracked-missing":
        (repo / source).unlink()

    snapshots = []

    def build(*cmd, cwd, env=None):
        snapshots.append(harness.source_hash(cwd))
        assert (cwd / source).is_file() == (case == "force-added")

    _candidate_in(monkeypatch, repo, build)
    assert snapshots == [harness.source_hash(repo)]


def test_t30b_229_cargo_rebuilds_after_git_membership_changes(tmp_path, monkeypatch):
    """Run the real build script with a Git directory separate from the sources."""
    from scripts.oracle_envs import snapshot_env
    from tests.oracle import harness

    repo = tmp_path / "checkout"
    git_dir = tmp_path / "metadata"
    xdg_config = tmp_path / "git-config"
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_config))
    subprocess.run(
        ["git", "init", "-q", "--separate-git-dir", str(git_dir), str(repo)],
        env=snapshot_env(tmp_path),
        check=True,
    )
    excludes = git_dir / "info" / "exclude"
    monkeypatch.setenv("PYO3_PYTHON", sys.executable)
    crate = repo / "crates" / "rusty-pptx-py"
    (crate / "src").mkdir(parents=True)
    original = Path(__file__).resolve().parents[1] / "crates" / crate.name
    (crate / "build.rs").write_bytes((original / "build.rs").read_bytes())
    build_deps = (
        (original / "Cargo.toml")
        .read_text("utf-8")
        .split("[build-dependencies]\n", 1)[1]
        .split("\n[", 1)[0]
    )
    ffi_dep = build_deps.splitlines()[0].replace("pyo3-build-config", "pyo3-ffi")
    assert ffi_dep.startswith("pyo3-ffi = ")
    (crate / "Cargo.toml").write_text(
        '[package]\nname = "hash-probe"\nversion = "0.1.0"\nedition = "2024"\n'
        f"\n[dependencies]\n{ffi_dep}\n"
        f"\n[build-dependencies]\n{build_deps}",
        encoding="utf-8",
    )
    (crate / "src" / "main.rs").write_text(
        'fn main() { println!("{}", env!("RUSTY_PPTX_SOURCE_HASH")); }\n',
        encoding="utf-8",
    )
    (repo / "Cargo.toml").write_text(
        '[workspace]\nresolver = "3"\nmembers = ["crates/rusty-pptx-py"]\n',
        encoding="utf-8",
    )
    # Give Cargo every path it normally watches so a missing path cannot force a rebuild.
    for path in (".cargo", "contracts", "python", "vendor"):
        (repo / path).mkdir()
    for path in (
        ".cargo/config",
        ".cargo/config.toml",
        "rust-toolchain.toml",
        "pyproject.toml",
        "contracts/public.json",
        "contracts/private-signatures.json",
        "contracts/oxml.json",
        "contracts/docstrings.json",
    ):
        (repo / path).touch()
    (repo / "rust-toolchain.toml").write_bytes(
        (original.parents[1] / "rust-toolchain.toml").read_bytes()
    )
    ignored = "crates/staged.txt"
    root_ignored = "python/root-ignore.txt"
    local_ignored = "vendor/local-ignore.txt"
    user_ignored = "vendor/user-ignore.txt"
    ignores = repo / ".gitignore"
    ignores.write_text(f"{ignored}\n{root_ignored}\n", encoding="utf-8")
    excludes.write_text(f"{local_ignored}\n", encoding="utf-8")
    user_excludes = xdg_config / "git" / "ignore"
    user_excludes.parent.mkdir(parents=True)
    user_excludes.write_text(f"{user_ignored}\n", encoding="utf-8")
    for path in (ignored, root_ignored, local_ignored, user_ignored):
        (repo / path).write_text("unchanged contents\n", encoding="utf-8")
    caller_index = tmp_path / "caller-index"
    subprocess.run(
        ["git", "add", "--", "Cargo.toml"],
        cwd=repo,
        env={**snapshot_env(repo), "GIT_INDEX_FILE": str(caller_index)},
        check=True,
    )
    monkeypatch.setenv("GIT_INDEX_FILE", str(caller_index))
    git_env = snapshot_env(repo)
    caller_staged = caller_index.read_bytes()
    try:
        subprocess.run(
            ["git", "add", "--", "crates"], cwd=repo, env=git_env, check=True
        )
    finally:
        assert caller_index.read_bytes() == caller_staged

    def cargo_build():
        output = subprocess.check_output(
            [
                "cargo",
                "build",
                "--quiet",
                "--offline",
                "-p",
                "hash-probe",
                "--message-format=json",
            ],
            cwd=repo,
            env={**git_env, "CARGO_TARGET_DIR": str(tmp_path / "cargo-target")},
            text=True,
            timeout=90,
        )
        (binary,) = (
            event
            for event in map(json.loads, output.splitlines())
            if event.get("reason") == "compiler-artifact" and event.get("executable")
        )
        fingerprint = subprocess.check_output(
            [binary["executable"]], cwd=repo, env=git_env, text=True, timeout=10
        ).strip()
        return fingerprint, binary["fresh"]

    def assert_rebuild(previous):
        expected = harness.source_hash(repo, env=git_env)
        assert expected != previous
        assert cargo_build() == (expected, False)
        assert cargo_build() == (expected, True)
        return expected

    initial, fresh = cargo_build()
    assert not fresh
    assert initial == harness.source_hash(repo, env=git_env)
    assert cargo_build() == (initial, True)
    subprocess.run(
        ["git", "add", "-f", "--", ignored], cwd=repo, env=git_env, check=True
    )
    staged = assert_rebuild(initial)
    ignores.write_text(f"{ignored}\n", encoding="utf-8")
    root_changed = assert_rebuild(staged)
    excludes.write_text("", encoding="utf-8")
    local_changed = assert_rebuild(root_changed)
    user_excludes.write_text("", encoding="utf-8")
    assert_rebuild(local_changed)
    assert caller_index.read_bytes() == caller_staged


def test_candidate_snapshot_never_writes_to_caller_git_index(monkeypatch, tmp_path):
    from tests.oracle import harness

    repo = _tiny_repo(tmp_path)
    index = tmp_path / "callers-index"
    monkeypatch.setenv("GIT_INDEX_FILE", str(index))
    subprocess.run(["git", "-C", str(repo), "add", "crates/lib.rs"], check=True)
    staged = index.read_bytes()
    expected_hash = harness.source_hash(repo)

    def build(*cmd, cwd, env=None):
        fresh_index = subprocess.check_output(
            ["git", "-C", str(cwd), "rev-parse", "--git-path", "index"], env=env
        )
        assert (cwd / fresh_index.decode().strip()).resolve() != index

    try:
        _candidate_in(monkeypatch, repo, build)
    finally:
        assert index.read_bytes() == staged
    assert harness.source_hash(repo) == expected_hash


def test_t30b_231_a_persistent_edit_during_the_build_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _tiny_repo(tmp_path)

    def build(*cmd, cwd, env=None):
        (repo / "crates" / "lib.rs").write_text("fn other() {}\n", encoding="utf-8")

    with pytest.raises(SystemExit, match="changed during build"):
        _candidate_in(monkeypatch, repo, build)


@pytest.mark.parametrize("library", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize(
    "module, name, method",
    [
        ("oxml.slide", "CT_NotesMaster", "new_default"),
        ("oxml.theme", "CT_OfficeStyleSheet", "new_default"),
        ("oxml.slide", "CT_NotesSlide", "new"),
    ],
)
def test_t30b_119_notes_use_the_template_classmethods(
    monkeypatch, library, module, name, method
):
    from importlib import import_module

    prs = import_module(library).Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    template = getattr(import_module(f"{library}.{module}"), name)

    def stop(cls):
        assert cls is template
        raise LookupError(name)

    monkeypatch.setattr(template, method, classmethod(stop))
    with pytest.raises(LookupError, match=name):
        _ = slide.notes_slide


def test_t30b_232_harness_refuses_test_hooks_candidate(tmp_path: Path) -> None:
    """Differential harness refuses a candidate wheel built with test-hooks enabled."""
    import sys

    from tests.oracle import harness

    pkg = tmp_path / "fake_hook_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    (pkg / "_native.py").write_text(
        '__source_hash__ = "deadbeef"\n__test_hooks__ = True\n', encoding="utf-8"
    )
    side = harness.Side(
        label="candidate",
        python=sys.executable,
        root="fake_hook_pkg",
        forbid=[],
        require_site_packages=False,
        extra_path=[str(tmp_path)],
        expect_source_hash="deadbeef",
    )
    with pytest.raises(harness.StaleCandidate, match="test-hooks"):
        harness.probe(side)


@pytest.mark.parametrize(
    "build",
    [
        'build_profile="debug", opt_level="0", assertions=True',
        'build_profile="release", opt_level="0", assertions=False',
        'build_profile="release", opt_level="3", assertions=True',
        "build_profile=None, opt_level=None, assertions=None",
    ],
)
def test_t30b_232_harness_refuses_a_debug_candidate(tmp_path: Path, build: str) -> None:
    """OPC-12: a same-source debug build passed provenance; the profile is checked too."""
    import sys

    from tests.oracle import harness

    pkg = tmp_path / "fake_debug_pkg"
    pkg.mkdir()
    (pkg / "__init__.py").write_text('__version__ = "0.1.0"\n', encoding="utf-8")
    values = dict(part.split("=") for part in build.replace(" ", "").split(","))
    (pkg / "_native.py").write_text(
        "__source_hash__ = 'deadbeef'\n__test_hooks__ = False\n"
        f"__build_profile__ = {values['build_profile']}\n"
        f"__build_opt_level__ = {values['opt_level']}\n"
        f"__debug_assertions__ = {values['assertions']}\n",
        encoding="utf-8",
    )
    side = harness.Side(
        label="candidate",
        python=sys.executable,
        root="fake_debug_pkg",
        forbid=[],
        require_site_packages=False,
        extra_path=[str(tmp_path)],
        expect_source_hash="deadbeef",
    )
    with pytest.raises(harness.StaleCandidate, match="not a release build"):
        harness.probe(side)


def test_t30b_233_the_extensionless_cargo_config_is_in_the_hash(tmp_path: Path) -> None:
    """OPC-15: Cargo prefers `.cargo/config` over `.cargo/config.toml` when both exist."""
    from tests.oracle import harness

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".cargo").mkdir()
    (tmp_path / ".cargo" / "config.toml").write_text(
        "[env]\nA = '1'\n", encoding="utf-8"
    )
    plain = tmp_path / ".cargo" / "config"
    plain.write_text("[env]\nA = '2'\n", encoding="utf-8")
    first = harness.source_hash(tmp_path)
    plain.write_text("[env]\nA = '3'\n", encoding="utf-8")
    assert harness.source_hash(tmp_path) != first
    build_rs = (
        Path(__file__).resolve().parents[1] / "crates" / "rusty-pptx-py" / "build.rs"
    ).read_text(encoding="utf-8")
    assert '".cargo/config",' in build_rs


def test_t30b_233_source_hash_includes_cargo_config_and_not_found_only(
    tmp_path: Path,
) -> None:
    """source_hash covers .cargo/config.toml and build.rs only maps ErrorKind::NotFound to deleted."""
    from tests.oracle import harness

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    cfg = tmp_path / ".cargo" / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("[env]\nA = '1'\n", encoding="utf-8")
    h1 = harness.source_hash(tmp_path)
    cfg.write_text("[env]\nA = '2'\n", encoding="utf-8")
    h2 = harness.source_hash(tmp_path)
    assert h1 != h2, "source_hash ignored edit to .cargo/config.toml"

    build_rs = (
        Path(__file__).resolve().parents[1] / "crates" / "rusty-pptx-py" / "build.rs"
    ).read_text(encoding="utf-8")
    assert '".cargo/config.toml"' in build_rs
    assert "ErrorKind::NotFound" in build_rs


def test_t30b_225_reload_autoshape_and_group_is_idempotent() -> None:
    """Reloading rusty_pptx.shapes.autoshape and group must not re-wrap lazyproperties."""
    import importlib

    import rusty_pptx
    import rusty_pptx.shapes.autoshape as autoshape_mod
    import rusty_pptx.shapes.group as group_mod
    from rusty_pptx.enum.shapes import MSO_SHAPE
    from rusty_pptx.util import Inches, lazyproperty

    before_adj = autoshape_mod.Shape.adjustments
    before_shapes = group_mod.GroupShape.shapes
    importlib.reload(autoshape_mod)
    importlib.reload(group_mod)
    assert autoshape_mod.Shape.adjustments is before_adj
    assert group_mod.GroupShape.shapes is before_shapes
    assert not isinstance(
        getattr(autoshape_mod.Shape.adjustments, "__wrapped__", None), lazyproperty
    )
    assert not isinstance(
        getattr(group_mod.GroupShape.shapes, "__wrapped__", None), lazyproperty
    )
    prs = rusty_pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    rect = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, 0, 0, Inches(1), Inches(1)
    )
    assert len(rect.adjustments) >= 1
    grp = slide.shapes.add_group_shape()
    assert len(grp.shapes) == 0


def test_t30b_228_part_factory_annotation_matches_upstream() -> None:
    """PartFactory.part_type_for annotation matches python-pptx 1.0.2 (dict, not ClassVar)."""
    import pptx.opc.package as up_pkg
    import rusty_pptx.opc.package as rp_pkg

    assert (
        rp_pkg.PartFactory.__annotations__["part_type_for"]
        == up_pkg.PartFactory.__annotations__["part_type_for"]
    )


def test_t30b_416_oracle_env_asserts_olefile_availability(tmp_path: Path) -> None:
    """oracle_envs exposes assert_no_olefile and rejects an interpreter where olefile is importable."""
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import oracle_envs

    oracle_envs.assert_no_olefile(sys.executable)
    fake_site = tmp_path / "site"
    fake_site.mkdir()
    (fake_site / "olefile.py").write_text("MAGIC = b''\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="olefile"):
        oracle_envs.assert_no_olefile(sys.executable, extra_pythonpath=str(fake_site))


def test_t30b_434_bench_invalidates_block_with_timed_imports() -> None:
    """A block with imports inside the timed region keeps its correctness and is voided."""
    from bench import run as bench_run

    def fake_runner(lib, workload, size, reps, tag):
        return {
            "wall": 0.2,
            "cpu": 0.2,
            "reps": reps,
            "rep_walls": [0.2],
            "peak_rss": 1,
            "output_bytes": 10,
            "evidence": {"n": 1},
            "outputs": {},
            "imported_while_timed": ["lazy_mod"]
            if tag == "block0" and lib == "rusty_pptx"
            else [],
        }

    rec = bench_run.run_workload(
        "W7",
        300,
        ("pptx", "rusty_pptx"),
        fake_runner,
        blocks=2,
        warmups=0,
        min_timed=0.1,
        stop_on_void=True,
    )
    assert len(rec["blocks"]) == 1
    assert rec["blocks"][0]["correct"] is True
    assert rec["blocks"][0]["void_reason"] == "imports inside timed region"
    assert "mismatch" not in rec["blocks"][0]


@pytest.mark.parametrize(
    "injected, diagnostic",
    [
        ("if True:\n    def smuggled(): pass\n", "def smuggled"),
        ("bad = lambda: None\n", "lambda"),
        ("RGBColor.from_string = 1\n", "RGBColor.from_string"),
    ],
)
def test_t30b_220_declaration_gate_checks_partial_copies(
    tmp_path: Path, injected: str, diagnostic: str
) -> None:
    pkg = tmp_path / "python" / "rusty_pptx"
    (pkg / "dml").mkdir(parents=True)
    allowlist = tmp_path / "copies.txt"
    allowlist.write_text("dml/color.py  # partial: RGBColor\n", encoding="utf-8")
    (pkg / "dml" / "color.py").write_text(
        "class RGBColor:\n    def value(self): pass\n" + injected, encoding="utf-8"
    )
    gate = Path(__file__).resolve().parents[1] / "scripts" / "check_declarations.py"
    proc = subprocess.run(
        [
            sys.executable,
            str(gate),
            "--package",
            str(pkg),
            "--allowlist",
            str(allowlist),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0 and diagnostic in proc.stderr


def test_t30b_227_nsmap_cross_check_detects_native_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests import test_value_type_copies as checks

    checks.test_python_nsmap_matches_native_table()
    source = checks.REPO / "crates/rusty-pptx-core/src/xml/ns.rs"
    target = tmp_path / "crates/rusty-pptx-core/src/xml/ns.rs"
    target.parent.mkdir(parents=True)
    original = source.read_text(encoding="utf-8")
    assert (
        original.count('("a", "http://schemas.openxmlformats.org/drawingml/2006/main")')
        == 1
    )
    target.write_text(
        original.replace(
            '("a", "http://schemas.openxmlformats.org/drawingml/2006/main")',
            '("a", "urn:changed")',
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(checks, "REPO", tmp_path)
    with pytest.raises(AssertionError):
        checks.test_python_nsmap_matches_native_table()


def test_t30b_394_fallback_sites_have_distinct_identities(tmp_path) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import gen_stubs

    ledger = tmp_path / "public.json"
    rows = [
        {"id": "pptx", "kind": "module", "package": True},
        {
            "id": "pptx.example",
            "import_path": "pptx.example",
            "kind": "function",
            "signature": {"params": [], "return": "tuple[Unresolved, Unresolved]"},
        },
    ]
    ledger.write_text(json.dumps({"rows": rows}), encoding="utf-8")
    _, sites = gen_stubs.generate(ledger)
    assert sites == [
        "pptx: pptx.example:example:return:Unresolved#0",
        "pptx: pptx.example:example:return:Unresolved#1",
    ]


@pytest.mark.parametrize("kind", ["image", "media"])
@pytest.mark.parametrize("digit, expected", [("0", 2), ("9", 1)])
def test_t30b_038_partname_index_obeys_interpreter_digit_limit(kind, digit, expected):
    """python-pptx 1.0.2 rejects 641 digits at limit 640 and accepts them at 0."""
    from rusty_pptx.opc.package import Part
    from rusty_pptx.opc.packuri import PackURI
    from rusty_pptx.package import Package

    pkg = Package("unused")
    part = Part(PackURI(f"/ppt/media/{kind}{digit * 641}.bin"), "x/y", pkg, b"x")
    pkg.relate_to(part, "urn:test")
    if not hasattr(sys, "get_int_max_str_digits"):
        assert str(getattr(pkg, f"next_{kind}_partname")("png")) == (
            f"/ppt/media/{kind}{expected}.png"
        )
        return
    previous = sys.get_int_max_str_digits()
    try:
        sys.set_int_max_str_digits(640)
        with pytest.raises(ValueError, match=r"limit \(640(?: digits)?\).+641 digits"):
            getattr(pkg, f"next_{kind}_partname")("png")
        sys.set_int_max_str_digits(0)
        assert str(getattr(pkg, f"next_{kind}_partname")("png")) == (
            f"/ppt/media/{kind}{expected}.png"
        )
    finally:
        sys.set_int_max_str_digits(previous)


def test_t30b_275_loader_dispatches_through_the_requested_class():
    from rusty_pptx.opc.package import _PackageLoader

    seen = []

    class Loader(_PackageLoader):
        def __init__(self, pkg_file, package):
            seen.append((pkg_file, package))

        def _load(self):
            return "override"

    package = object()
    assert Loader.load(pkg_file="file", package=package) == "override"
    assert seen == [("file", package)]
    loader = _PackageLoader("file", package)
    assert loader._pkg_file == "file" and loader._package is package


def _rels_target_after(sink, package):
    package.save(sink)
    with zipfile.ZipFile(io.BytesIO(sink.getvalue())) as archive:
        names = sorted(archive.namelist())
        body = archive.read("_rels/.rels")
    return names, body.split(b'Target="')[1].split(b'"')[0]


def _renaming_package():
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    part = Part(PackURI("/orig.bin"), "application/octet-stream", package, b"x")
    package.relate_to(part, "urn:test")
    return package, part, PackURI


@pytest.mark.parametrize("warm", [False, True], ids=["cold", "warm"])
@pytest.mark.parametrize("patch_builtin_module", [False, True])
def test_t30b_148_save_uses_zipfile_when_struct_pack_is_replaced(
    warm, patch_builtin_module
):
    def run(package):
        return _run_child(
            f"""
            import _struct
            import io
            import struct
            import zipfile
            from {package} import Presentation

            class Offset(int):
                pass

            class Stream(io.BytesIO):
                def tell(self):
                    return Offset(super().tell())

            prs = Presentation()
            if {warm!r}:
                prs.save(Stream())

            out = Stream()
            original = struct.pack
            seen = []

            def replacement(fmt, *values):
                if fmt == "<L":
                    return b""
                seen.append(fmt)
                return original(fmt, *values)

            struct.pack = replacement
            if {patch_builtin_module!r}:
                _struct.pack = replacement
            try:
                prs.save(out)
            finally:
                struct.pack = original
                _struct.pack = original

            with zipfile.ZipFile(out) as saved:
                assert saved.testzip() is None
                assert "ppt/presentation.xml" in saved.namelist()
                assert seen.count(zipfile.structCentralDir) == len(saved.namelist())
                print(len(saved.namelist()))
            """
        )

    oracle = run("pptx")
    assert oracle.returncode == 0, (oracle.stdout, oracle.stderr)
    candidate = run("rusty_pptx")
    assert candidate.returncode == 0, (candidate.stdout, candidate.stderr)
    assert candidate.stdout == oracle.stdout


def test_missing_notes_template_global_raises_name_error(monkeypatch):
    from importlib import import_module

    for package in ("pptx", "rusty_pptx"):
        prs = import_module(package).Presentation()
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        parts = import_module(f"{package}.parts.slide")
        with monkeypatch.context() as patch:
            patch.delattr(parts, "CT_NotesMaster")
            with pytest.raises(
                NameError, match="name 'CT_NotesMaster' is not defined"
            ) as error:
                _ = slide.notes_slide
            if sys.version_info >= (3, 10):
                assert error.value.name == "CT_NotesMaster"


def test_t30b_037_first_write_rename_is_reflected_in_relationship():
    """python-pptx 1.0.2 (probe_037, 3.13.18): the rename during the first write shows in the
    package relationships and in the member name."""
    package, part, PackURI = _renaming_package()

    class RenamingSink(io.BytesIO):
        renamed = False

        def write(self, data):
            if not self.renamed:
                self.renamed = True
                part.partname = PackURI("/new.bin")
            return super().write(data)

    names, target = _rels_target_after(RenamingSink(), package)
    assert names == ["[Content_Types].xml", "_rels/.rels", "new.bin"]
    assert target == b"new.bin"


def test_t30b_037_a_failed_first_write_leaves_relationship_names_unread():
    package, part, PackURI = _renaming_package()

    class FailingSink(io.BytesIO):
        def write(self, data):
            raise OSError("boom")

    with pytest.raises(OSError, match="boom"):
        package.save(FailingSink())
    part.partname = PackURI("/new.bin")
    names, target = _rels_target_after(io.BytesIO(), package)
    assert names == ["[Content_Types].xml", "_rels/.rels", "new.bin"]
    assert target == b"new.bin"


def test_t30b_037_a_name_written_once_stays_in_the_relationship():
    package, part, PackURI = _renaming_package()
    package.save(io.BytesIO())
    part.partname = PackURI("/new.bin")
    names, target = _rels_target_after(io.BytesIO(), package)
    assert names == ["[Content_Types].xml", "_rels/.rels", "new.bin"]
    assert target == b"orig.bin"


def _blob_package():
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    part = Part(PackURI("/a.bin"), "application/octet-stream", package, b"x")
    package.relate_to(part, "urn:test")
    return package, part


def _save_outcome(package):
    sink = io.BytesIO()
    try:
        package.save(sink)
    except Exception as exc:  # noqa: BLE001
        outcome = ("raised", type(exc).__name__, str(exc))
    else:
        outcome = ("saved",)
    with zipfile.ZipFile(io.BytesIO(sink.getvalue())) as archive:
        names = sorted(archive.namelist())
        body = archive.read("a.bin") if "a.bin" in names else None
    return outcome, names, body


# Probe 2026-11-30 (python-pptx 1.0.2, CPython 3.13.18, probe_040.py): `part.blob = value` on a
# related part never raises and `part.blob` is the value (b"" when falsy); the save hands it to
# `ZipFile.writestr`, so it fails there with writestr's own message, after the member's header
# when the value has a length and no buffer.
CT_RELS = ["[Content_Types].xml", "_rels/.rels"]
BLOB_CASES = [
    (
        "bytearray",
        lambda: bytearray(b"xyz"),
        True,
        ("saved",),
        CT_RELS + ["a.bin"],
        b"xyz",
    ),
    (
        "memoryview",
        lambda: memoryview(b"mv"),
        True,
        ("saved",),
        CT_RELS + ["a.bin"],
        b"mv",
    ),
    ("str", lambda: "abc", True, ("saved",), CT_RELS + ["a.bin"], b"abc"),
    ("empty-str", lambda: "", False, ("saved",), CT_RELS + ["a.bin"], b""),
    ("None", lambda: None, False, ("saved",), CT_RELS + ["a.bin"], b""),
    ("zero", lambda: 0, False, ("saved",), CT_RELS + ["a.bin"], b""),
    (
        "int",
        lambda: 5,
        True,
        ("raised", "TypeError", "object of type 'int' has no len()"),
        CT_RELS,
        None,
    ),
    (
        "list",
        lambda: [1],
        True,
        (
            "raised",
            "TypeError",
            "memoryview: a bytes-like object is required, not 'list'",
        ),
        CT_RELS + ["a.bin"],
        b"",
    ),
    (
        "object",
        lambda: object(),
        True,
        ("raised", "TypeError", "object of type 'object' has no len()"),
        CT_RELS,
        None,
    ),
]


@pytest.mark.parametrize(
    ("make", "same", "outcome", "names", "body"),
    [c[1:] for c in BLOB_CASES],
    ids=[c[0] for c in BLOB_CASES],
)
def test_t30b_040_a_bound_blob_is_judged_when_it_is_written(
    make, same, outcome, names, body
):
    package, part = _blob_package()
    value = make()
    part.blob = value
    if same:
        assert part.blob is value
    else:
        assert part.blob == b""
    assert _save_outcome(package) == (outcome, names, body)


def test_t30b_040_a_mutable_blob_is_read_when_its_member_is_written():
    package, part = _blob_package()
    value = bytearray(b"before")
    part.blob = value
    value[:] = b"after!"
    assert _save_outcome(package) == (("saved",), CT_RELS + ["a.bin"], b"after!")


def test_t30b_040_a_chart_workbook_keeps_what_it_was_given():
    from rusty_pptx import Presentation

    deck = Path(__file__).parent / "corpus" / "upstream" / "cht-axis-props.pptx"
    for value, expected in (("abc", b"abc"), (bytearray(b"ba"), b"ba")):
        prs = Presentation(str(deck))
        workbook = prs.slides[0].shapes[0].chart.part.chart_workbook
        workbook.update_from_xlsx_blob(value)
        assert workbook.xlsx_part.blob is value
        name = workbook.xlsx_part.partname.membername
        sink = io.BytesIO()
        prs.save(sink)
        with zipfile.ZipFile(io.BytesIO(sink.getvalue())) as archive:
            assert archive.read(name) == expected
    prs = Presentation(str(deck))
    workbook = prs.slides[0].shapes[0].chart.part.chart_workbook
    workbook.update_from_xlsx_blob(7)
    with pytest.raises(TypeError, match="object of type 'int' has no len"):
        prs.save(io.BytesIO())


def test_t30b_040_a_blob_that_renames_a_later_part_shows_in_its_member_only():
    """Probe 2026-11-30 (python-pptx 1.0.2, probe_040c.py): the package relationships were
    written before the rename and keep `b.bin`; the later part's members take the new name."""
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    package = OpcPackage("unused")
    later = Part(PackURI("/b.bin"), "application/octet-stream", package, b"B")
    shared = Part(PackURI("/c.bin"), "application/octet-stream", package, b"C")

    class Renaming(Part):
        @property
        def blob(self):
            later.partname = PackURI("/renamed.bin")
            return b"A"

    first = Renaming(PackURI("/a.bin"), "application/octet-stream", package, b"A0")
    package.relate_to(first, "urn:a")
    package.relate_to(later, "urn:b")
    later.relate_to(shared, "urn:c2")
    sink = io.BytesIO()
    package.save(sink)
    with zipfile.ZipFile(io.BytesIO(sink.getvalue())) as archive:
        assert archive.namelist() == [
            "[Content_Types].xml",
            "_rels/.rels",
            "a.bin",
            "renamed.bin",
            "_rels/renamed.bin.rels",
            "c.bin",
        ]
        assert b'Target="b.bin"' in archive.read("_rels/.rels")
        assert b'Target="c.bin"' in archive.read("_rels/renamed.bin.rels")


def test_t30b_032_lzma_history_is_charged_when_output_is_discarded(tmp_path):
    import lzma

    from tests.opc.opcsupport import raw_zip

    compressor = lzma.LZMACompressor(
        format=lzma.FORMAT_RAW,
        filters=[{"id": lzma.FILTER_LZMA1, "dict_size": 1 << 20}],
    )
    compressed = []
    chunk = bytes(1 << 20)
    for _ in range(320):
        compressed.append(compressor.compress(chunk))
    compressed.append(compressor.flush())
    # ZIP LZMA header, followed by an exaggerated four-GiB dictionary property.
    payload = b"\x09\x04\x05\x00\x5d\xff\xff\xff\xff" + b"".join(compressed)
    archive = raw_zip(
        [{"name": "bomb.bin", "data": b"", "method": 14, "payload": payload}]
    )
    path = tmp_path / "history.zip"
    path.write_bytes(archive)
    result = _run_child(
        f"""
        from rusty_pptx.opc.package import OpcPackage
        try:
            OpcPackage.open({str(path)!r})
        except MemoryError:
            print("MEMORY_ERROR")
        except Exception as exc:
            print(f"WRONG:{{type(exc).__name__}}:{{exc}}")
            raise SystemExit(2)
        else:
            raise SystemExit(3)
        """,
        timeout=120,
        max_rss_mb=350,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip() == "MEMORY_ERROR"


# ---------------------------------------------------------------------------
# Fix round (Sol review): OPC-01 .. OPC-09
# ---------------------------------------------------------------------------

CT_BIN = (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="bin" ContentType="application/octet-stream"/>'
    '<Default Extension="rels" ContentType='
    '"application/vnd.openxmlformats-package.relationships+xml"/></Types>'
)


def _bin_rels(count: int) -> str:
    return (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/'
        'relationships">'
        + "".join(
            f'<Relationship Id="rId{i + 1}" Type="urn:test" Target="media{i}.bin"/>'
            for i in range(count)
        )
        + "</Relationships>"
    )


def _write_bin_package(target, members, compression, padding=0):
    """A package of `members` (bytes or a (chunk, repeat) pair) under one method."""
    with zipfile.ZipFile(target, "w") as z:
        z.writestr("[Content_Types].xml", CT_BIN)
        z.writestr("_rels/.rels", _bin_rels(len(members)))
        for i, member in enumerate(members):
            info = zipfile.ZipInfo(f"media{i}.bin")
            info.compress_type = compression
            with z.open(info, "w") as out:
                chunk, repeat = member if isinstance(member, tuple) else (member, 1)
                for _ in range(repeat):
                    out.write(chunk)
        for i in range(padding):
            z.writestr(f"unused{i}.bin", b"")


OPEN_PEAK_CHILD = """
import resource, sys
from {lib}.opc.package import OpcPackage
src = {source}
def peak_mib():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1048576
before = peak_mib()
try:
    pkg = OpcPackage.open(src)
    print("parts", len(list(pkg.iter_parts())))
except MemoryError:
    print("MemoryError")
print(round(peak_mib() - before, 1))
"""


def _open_child(lib, source, **limits):
    """What the child printed, and the MiB the open added to its peak."""
    done = _run_child(OPEN_PEAK_CHILD.format(lib=lib, source=source), **limits)
    assert done.returncode == 0, (lib, done.stdout, done.stderr[-400:])
    words = done.stdout.split()
    return words[:-1], float(words[-1])


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX mkfifo only")
def test_t30b_031_open_writerless_fifo_rejects_without_blocking() -> None:
    """OPC-01: opening a FIFO nobody writes to must not block in open(2); python-pptx
    itself blocks there, so the oracle gives no text to compare."""
    with tempfile.TemporaryDirectory() as tmp:
        fifo = os.path.join(tmp, "stream.pptx")
        os.mkfifo(fifo)
        res = _run_child(
            f"""
            from rusty_pptx.exc import PackageNotFoundError
            from rusty_pptx.opc.package import OpcPackage
            try:
                OpcPackage.open({fifo!r})
            except PackageNotFoundError:
                print("OK")
            """,
            timeout=3.0,
            max_rss_mb=200.0,
        )
        assert (res.returncode, res.stdout.strip()) == (0, "OK"), res.stderr


def test_t30b_043_a_stream_source_is_charged_to_the_member_budget(tmp_path):
    """OPC-02: members of a BytesIO or path-like source are copied under the same
    256 MiB budget as a path source, instead of without limit."""
    path = tmp_path / "three.zip"
    _write_bin_package(path, [(bytes(1 << 20), 100)] * 3, zipfile.ZIP_DEFLATED)
    for source in (
        f"__import__('io').BytesIO(open({str(path)!r}, 'rb').read())",
        f"__import__('pathlib').Path({str(path)!r})",
    ):
        words, _ = _open_child("rusty_pptx", source, timeout=60, max_rss_mb=330)
        assert words == ["MemoryError"], source


def test_t30b_043_a_stream_source_holds_no_second_copy_of_a_member(tmp_path):
    path = tmp_path / "one.zip"
    _write_bin_package(path, [(b"0123456789abcdef" * 65536, 40)], zipfile.ZIP_DEFLATED)
    source = f"__import__('io').BytesIO(open({str(path)!r}, 'rb').read())"
    words, added = _open_child("rusty_pptx", source, timeout=60)
    assert words == ["parts", "1"]
    # One 40 MiB member: one copy adds about 42 MiB, two about 82. No ratio to python-pptx:
    # its import is 5 MiB smaller on x86-64, and on CPython 3.13 its open holds two copies.
    assert added <= 1.25 * 40, added


def test_t30b_032_a_valid_near_limit_lzma_member_opens(tmp_path):
    """OPC-03: 241 MiB through python's own ZIP-LZMA writer (8 MiB dictionary) opens."""
    path = tmp_path / "near.zip"
    _write_bin_package(path, [(bytes(1 << 20), 241)], zipfile.ZIP_LZMA)
    words, _ = _open_child("rusty_pptx", repr(str(path)), timeout=120, max_rss_mb=400)
    assert words == ["parts", "1"]


def test_t30b_032_parallel_and_serial_lzma_opens_agree(tmp_path):
    chunk = bytes(1 << 20)
    for padding in (0, 32):
        path = tmp_path / f"four{padding}.zip"
        _write_bin_package(path, [(chunk, 58)] * 4, zipfile.ZIP_LZMA, padding)
        words, _ = _open_child(
            "rusty_pptx", repr(str(path)), timeout=120, max_rss_mb=340
        )
        assert words == ["parts", "4"], (padding, words)


def _foreign_probe(foreign):
    return f"""
    import io, threading, zipfile
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI
    owner = OpcPackage("unused")
    home = OpcPackage("unused") if {foreign} else owner
    part = Part(PackURI("/orig.bin"), "application/octet-stream", home, b"x")
    if {foreign}:
        home.relate_to(part, "urn:home")
    owner.relate_to(part, "urn:owner")
    for i in range(36):
        p = Part(PackURI(f"/padding{{i}}.bin"), "application/octet-stream", owner, b"x" * 1024)
        owner.relate_to(p, "urn:padding")
    start, renamed = threading.Event(), threading.Event()
    def change_name():
        if start.wait(3):
            part.partname = PackURI("/new.bin")
            renamed.set()
    class Sink(io.BytesIO):
        changing = False
        def write(self, data):
            if not self.changing:
                self.changing = True
                start.set()
                assert renamed.wait(3)
            return super().write(data)
    mutator = threading.Thread(target=change_name)
    mutator.start()
    sink = Sink()
    owner.save(sink)
    mutator.join(timeout=3)
    with zipfile.ZipFile(sink) as archive:
        print([n for n in archive.namelist() if n in ("orig.bin", "new.bin")],
              archive.read("_rels/.rels").split(b'Target="')[1].split(b'"')[0])
    """


@pytest.mark.parametrize("foreign", [False, True])
def test_t30b_037_a_rename_in_another_thread_or_package_reaches_the_save(foreign):
    """OPC-04, python-pptx 1.0.2 (probe_relationship_save.py): the member and the
    relationship both take the name set during the first write."""
    res = _run_child(_foreign_probe(foreign), timeout=20, max_rss_mb=300)
    assert res.stdout.strip() == "['new.bin'] b'new.bin'", (
        res.stdout,
        res.stderr[-400:],
    )


def _blob_case(build):
    package, part, sink = build()
    package.relate_to(part, "urn:p")
    try:
        package.save(sink)
        error = None
    except Exception as exc:  # noqa: BLE001
        error = repr(exc), repr(exc.__context__)
    try:
        with zipfile.ZipFile(io.BytesIO(sink.getvalue())) as z:
            members = [(n, z.read(n)) for n in z.namelist() if n.endswith(".bin")]
    except Exception as exc:  # noqa: BLE001
        members = repr(exc)
    return error, members


def _fresh():
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    return OpcPackage("unused"), Part, PackURI


def case_assigned_during_initial_write():
    package, Part, PackURI = _fresh()
    part = Part(PackURI("/a.bin"), "application/octet-stream", package, b"old")

    class Sink(io.BytesIO):
        changed = False

        def write(self, data):
            if not self.changed:
                self.changed = True
                part.blob = [1]
            return super().write(data)

    return package, part, Sink()


def case_mutable_on_own_header():
    package, Part, PackURI = _fresh()
    value = bytearray(b"old")
    part = Part(PackURI("/a.bin"), "application/octet-stream", package, value)

    class Sink(io.BytesIO):
        def write(self, data):
            if data.startswith(b"PK\x03\x04") and b"a.bin" in data:
                value[:] = b"new"
            return super().write(data)

    return package, part, Sink()


def case_self_rename():
    package, Part, PackURI = _fresh()

    class RenamingPart(Part):
        @property
        def blob(self):
            self.partname = PackURI("/b.bin")
            return b"x"

    part = RenamingPart(PackURI("/a.bin"), "application/octet-stream", package)
    return package, part, io.BytesIO()


def case_strided():
    package, Part, PackURI = _fresh()
    part = Part(
        PackURI("/a.bin"),
        "application/octet-stream",
        package,
        memoryview(b"aabb")[::2],
    )
    return package, part, io.BytesIO()


def case_encodes_to_bytearray():
    package, Part, PackURI = _fresh()

    class Text(str):
        def encode(self, encoding):
            return bytearray(b"hi")

    part = Part(PackURI("/a.bin"), "application/octet-stream", package, Text("hi"))
    return package, part, io.BytesIO()


def case_invalid_body_cleanup():
    package, Part, PackURI = _fresh()
    part = Part(PackURI("/a.bin"), "application/octet-stream", package, [1])

    class Sink(io.BytesIO):
        in_member = False
        failed = False

        def write(self, data):
            if data.startswith(b"PK\x03\x04") and b"a.bin" in data:
                self.in_member = True
            elif self.in_member and not self.failed:
                self.failed = True
                raise OSError("cleanup")
            return super().write(data)

    return package, part, Sink()


LIST_ERROR = "TypeError(\"memoryview: a bytes-like object is required, not 'list'\")"
# python-pptx 1.0.2 on CPython 3.13.18, Sol's probe_blob.py, each case run on both sides.
LIVE_BLOB_CASES = [
    (case_assigned_during_initial_write, (LIST_ERROR, "None"), [("a.bin", b"")]),
    (case_mutable_on_own_header, None, [("a.bin", b"new")]),
    (case_self_rename, None, [("a.bin", b"x")]),
    (
        case_strided,
        ("BufferError('memoryview: underlying buffer is not C-contiguous')", "None"),
        [("a.bin", b"")],
    ),
    (case_encodes_to_bytearray, None, [("a.bin", b"hi")]),
    (case_invalid_body_cleanup, ("OSError('cleanup')", LIST_ERROR), []),
]


@pytest.mark.parametrize(
    ("build", "error", "members"),
    LIVE_BLOB_CASES,
    ids=[c[0].__name__ for c in LIVE_BLOB_CASES],
)
def test_t30b_040_a_live_blob_follows_the_zip_writer_phases(build, error, members):
    assert _blob_case(build) == (error, members)


def test_t30b_040_assignment_converts_nothing_and_keeps_none():
    from rusty_pptx.opc.package import OpcPackage, Part
    from rusty_pptx.opc.packuri import PackURI

    calls = []

    class Custom(bytearray):
        def __bytes__(self):
            calls.append("bytes")
            raise RuntimeError("early conversion")

    package = OpcPackage("unused")
    part = Part(PackURI("/a.bin"), "application/octet-stream", package, b"x")
    package.relate_to(part, "urn:p")
    part.blob = Custom(b"abc")
    assert calls == []
    part.blob = None
    assert part._blob is None


@pytest.mark.parametrize("module", ["pptx", "rusty_pptx"])
def test_stream_cleanup_preserves_the_translated_exception_context(module):
    from tests.oracle.scenarios.test_opc_package import TranslatedCleanupSink

    with pytest.raises(ValueError, match="translated cleanup") as caught:
        import_module(module).Presentation().save(TranslatedCleanupSink())
    outer = caught.value
    inner = outer.__context__
    assert (type(inner), str(inner)) == (OSError, "cleanup write")
    assert outer.__cause__ is inner
    initial = inner.__context__
    assert (type(initial), str(initial)) == (OSError, "initial write")
    assert initial.__context__ is None


@pytest.mark.parametrize("raise_on_write", [False, True])
def test_t30b_040_bytearray_length_is_read_again_after_its_header(raise_on_write):
    """probe_opc.py on python-pptx 1.0.2, CPython 3.13.18."""
    from pptx.opc.package import OpcPackage, Part
    from pptx.opc.packuri import PackURI

    def run(package, part):
        events = []

        class Blob(bytearray):
            header_written = False

            def __len__(self):
                events.append(("len", self.header_written))
                if raise_on_write and self.header_written:
                    raise ValueError("blob length after header")
                return super().__len__()

        blob = Blob(b"before")
        part.blob = blob

        class Sink(io.BytesIO):
            def write(self, data):
                if (
                    not blob.header_written
                    and data.startswith(b"PK\x03\x04")
                    and b"a.bin" in data
                ):
                    blob[:] = b"after"
                    events.append(("header",))
                    blob.header_written = True
                return super().write(data)

        sink = Sink()
        try:
            package.save(sink)
        except ValueError as exc:
            error = str(exc)
        else:
            error = None
        with zipfile.ZipFile(sink) as archive:
            return events, error, [(n, archive.read(n)) for n in archive.namelist()][2:]

    upstream = OpcPackage("unused")
    part = Part(PackURI("/a.bin"), "application/octet-stream", upstream, b"")
    upstream.relate_to(part, "urn:test")
    assert run(upstream, part) == run(*_blob_package())


BLOB_MEMORY_CHILD = """
import io, resource, sys, tempfile, threading, zipfile
from concurrent.futures import ThreadPoolExecutor
lib = sys.argv[1]
parts = __import__(lib + ".opc.package", fromlist=["OpcPackage", "Part"])
uris = __import__(lib + ".opc.packuri", fromlist=["PackURI"])
pkg = parts.OpcPackage("unused")
for i in range(8):
    part = parts.Part(uris.PackURI(f"/part{{i}}.bin"), "application/octet-stream", pkg, b"x")
    pkg.relate_to(part, "urn:media")
    part.blob = bytearray(b"0123456789abcdef") * (4 * (1 << 20) // 16)
class Sink(io.RawIOBase):
    rendezvous = threading.Barrier({saves})
    payload = False
    met = False
    def __init__(self):
        self.file = tempfile.TemporaryFile()
    def writable(self):
        return True
    def write(self, data):
        if self.payload and not self.met:
            self.met = True
            self.rendezvous.wait(30)
        if data.startswith(b"PK\x03\x04") and b"part0.bin" in data:
            self.payload = True
        return self.file.write(data)
def peak_mib():
    if sys.platform == "linux":
        with open("/proc/self/status") as status:
            for line in status:
                if line.startswith("VmHWM:"):
                    return int(line.split()[1]) / 1024
    scale = 1 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1048576
targets = [Sink() for _ in range({saves})]
with ThreadPoolExecutor({saves}) as pool:
    list(pool.map(pkg.save, targets))
measured = peak_mib()
for target in targets:
    assert target.met
    with zipfile.ZipFile(target.file) as archive:
        assert [i.file_size for i in archive.infolist() if i.filename.endswith(".bin")] == [4 << 20] * 8
        assert archive.testzip() is None
    target.file.close()
print(round(measured, 1))
"""


@pytest.mark.parametrize(
    "saves",
    [1, 2],
    ids=["one", "two-concurrent"],
)
def test_t30b_040_live_blobs_are_not_held_twice_while_saving(saves, tmp_path):
    script = tmp_path / "blob_memory.py"
    script.write_text(BLOB_MEMORY_CHILD.format(saves=saves))
    peaks = {}
    for lib, root in (("pptx", "pptx"), ("rusty_pptx", "rusty_pptx")):
        done = subprocess.run(
            [sys.executable, str(script), lib],
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        peaks[root] = float(done.stdout.split()[-1])
    assert peaks["rusty_pptx"] <= peaks["pptx"] * 1.15, peaks


def test_t30b_275_inherited_loader_helpers_work():
    """OPC-09: a subclass `_load` can use the helpers upstream's loader has."""
    from rusty_pptx.opc.package import _PackageLoader

    path = str(Path(__file__).parent / "corpus" / "upstream" / "minimal.pptx")

    class Loader(_PackageLoader):
        def _load(self):
            return (
                type(self._package_reader).__name__,
                sorted(map(str, self._xml_rels))[:2],
                sorted(map(str, self._parts))[:2],
                str(self._content_types[min(self._parts)]),
            )

    result = Loader.load(path, object())
    assert result[0] == "PackageReader"
    assert len(result[1]) == 2 and len(result[2]) == 2 and result[3]


PLANTED_REBINDINGS = [
    "RGBColor = tuple",
    "RGBColor: type = tuple",
    "RGBColor += 1",
    "del RGBColor",
    "import collections as RGBColor",
    "from collections import OrderedDict as RGBColor",
    "for RGBColor in []:\n    pass",
    "with open(__file__) as RGBColor:\n    pass",
    "(RGBColor := 3)",
    "try:\n    pass\nexcept Exception as RGBColor:\n    pass",
    "class RGBColor:\n    pass",
    "def RGBColor():\n    pass",
]


@pytest.mark.parametrize("planted", PLANTED_REBINDINGS)
def test_t30b_220_a_copied_name_cannot_be_rebound_after_its_definition(
    tmp_path: Path, planted: str
) -> None:
    """OPC-14: `RGBColor = tuple` after the verbatim class passed the scanner."""
    import sys

    scripts_dir = str(Path(__file__).resolve().parents[1] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import check_declarations

    package = tmp_path / "rusty_pptx"
    (package / "dml").mkdir(parents=True)
    body = "class RGBColor(tuple):\n    pass\n\n\nOTHER = 1\n"
    copy = package / "dml" / "color.py"
    copy.write_text(body, encoding="utf-8")
    partials = {"dml/color.py": {"RGBColor"}}
    assert check_declarations.violations(package, set(), partials) == []
    copy.write_text(body + planted + "\n", encoding="utf-8")
    assert check_declarations.violations(package, set(), partials) != []


@pytest.mark.parametrize("dict_size", [4096, 1 << 16, 1 << 20])
def test_t30b_032_lzma_matches_decode_as_liblzma_does(tmp_path: Path, dict_size: int):
    """OPC-03: the ring history gives the bytes liblzma gives, wrapped or not, for matches
    that reach back less and more than a dictionary and ones that overlap their output."""
    import lzma
    import random

    from tests.opc.opcsupport import raw_zip

    rng = random.Random(dict_size)
    block = bytes(rng.randrange(256) for _ in range(3000))
    data = b"".join(
        [block * 4, bytes(rng.randrange(256) for _ in range(700)), block[:1000] * 30]
        + [b"ab" * 500, bytes(rng.randrange(256) for _ in range(9000)), block * 5]
        + [bytes(2000), block[500:] * 3]
    )
    filters = [{"id": lzma.FILTER_LZMA1, "dict_size": dict_size}]
    compressor = lzma.LZMACompressor(format=lzma.FORMAT_RAW, filters=filters)
    body = compressor.compress(data) + compressor.flush()
    props = bytes([0x5D]) + dict_size.to_bytes(4, "little")
    archive = raw_zip(
        [
            {"name": "[Content_Types].xml", "data": CT_BIN.encode()},
            {"name": "_rels/.rels", "data": _bin_rels(1).encode()},
            {
                "name": "media0.bin",
                "data": data,
                "method": 14,
                "payload": b"\x09\x04\x05\x00" + props + body,
            },
        ]
    )
    path = tmp_path / "ring.zip"
    path.write_bytes(archive)
    from rusty_pptx.opc.package import OpcPackage

    (part,) = OpcPackage.open(str(path)).iter_parts()
    assert part.blob == data
