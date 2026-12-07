"""Scenarios the harness tests run against the synthetic libraries in tests/oracle/fakes."""

import atexit
import datetime as dt
import os
import subprocess
import sys
import time

from tests.oracle.harness import synthetic


@synthetic
def scn_length(m, out):
    return m.root.length()


@synthetic
def scn_pair(m, out):
    return m.root.pair()


@synthetic
def scn_fail(m, out):
    m.root.fail()


@synthetic
def scn_exception_context(m, out, *, translate=True):
    def fail():
        try:
            raise OSError("initial write")
        finally:
            if translate:
                try:
                    raise OSError("cleanup write")
                except OSError:
                    raise ValueError("translated cleanup") from None
            raise ValueError("translated cleanup") from None

    m.attempt_with_context("write", fail)


@synthetic
def scn_stderr(m, out, *, noisy=False):
    if noisy:
        print("Python diagnostic", file=sys.stderr, flush=True)
        os.write(2, b"native diagnostic\r\n\xff")
    return 17


@synthetic
def scn_save(m, out):
    m.root.save(out)


@synthetic
def scn_side_effect(m, out):
    counter = m.root.Counter()
    m.attempt("bump(-1)", counter.bump, -1)
    return counter.value


@synthetic
def scn_spy(m, out):
    lib = m.root
    a, b, control = lib.Spy("a"), lib.Spy("b"), lib.Spy("control")
    lib.arm(out)
    repr(control)
    nested = [a, (b, {"k": a}), frozenset({1}), lib.SpyInt(5), lib.SpyList([a])]
    m.record("nested", nested)
    m.attempt("raises-with-proxy", _raise, a)
    return a, b


def _raise(obj):
    raise ValueError(obj)


@synthetic
def scn_attempt_keywords_named_like_its_own(m, out):
    echo = lambda **kw: sorted(kw)
    m.attempt("call", echo, label=1, fn=2, encode=3)
    m.attempt_clock("clock", echo, label=1, fn=2)
    m.attempt_workbook("book", echo, label=1, fn=2)


@synthetic
def scn_noop(m, out):
    return None


@synthetic
def scn_messages(m, out):
    with open(os.path.join(out, "x.bin"), "wb") as f:
        f.write(b"1")
    return ValueError(f"cannot open {os.path.join(out, 'x.bin')} at {object()!r}")


@synthetic
def scn_identity(m, out):
    a = m.root.Counter()
    m.relate("a~a", a, a)
    return a, a, m.root.Counter()


@synthetic
def scn_fixture(m, out):
    return len(m.fixture_bytes("minimal.pptx"))


@synthetic
def scn_crash(m, out):
    os._exit(7)


@synthetic
def scn_hang(m, out):
    while True:
        pass


# About 700 MB inside one C loop, which holds the GIL: bounded, so a missing cap costs
# memory and time but never the machine.
HOG = "held = list(range(20_000_000)); import time; time.sleep(5)"


@synthetic
def scn_hog(m, out):
    held = list(range(20_000_000))
    time.sleep(5)
    return len(held)


@synthetic
def scn_hog_child(m, out):
    subprocess.run([sys.executable, "-c", HOG], check=True)


@synthetic
def scn_unencodable(m, out):
    class Meta(type):
        @property
        def __module__(cls):
            raise RuntimeError("no module")

    class Anonymous(metaclass=Meta):
        pass

    try:
        m.record("swallowed?", Anonymous())
    except Exception:  # noqa: BLE001
        return "the scenario swallowed a harness fault"
    return None


@synthetic
def scn_missing_fixture(m, out):
    try:
        m.fixture("no-such-deck.pptx")
    except Exception:  # noqa: BLE001
        return "the scenario swallowed a harness fault"
    return None


@synthetic
def scn_value_types(m, out):
    util, shapes = m.imp("util"), m.imp("enum.shapes")
    return (
        util.Emu(914400),
        shapes.MSO_SHAPE.RECTANGLE,
        m.imp("dml.color").RGBColor(1, 2, 3),
    )


@synthetic
def scn_bad_exit(m, out):
    atexit.register(os._exit, 5)


@synthetic
def scn_files(m, out):
    deck = m.fixture("minimal.pptx")
    kept = m.fixture("test.pptx")
    os.mkdir(os.path.join(out, "empty"))
    os.remove(m.fixture("sld-blank.pptx"))
    if m.name == "fakelib_b":
        with open(deck, "ab") as f:
            f.write(b"!")
        os.mkdir(os.path.join(out, "also-empty"))
    return kept is not None


@synthetic
def scn_workbook(m, out):
    m.generated_workbook("ppt/embeddings/Microsoft_Excel_Sheet1.xlsx")
    with open(os.path.join(out, "a.pptx"), "wb") as f:
        f.write(m.fixture_bytes("minimal.pptx"))
    if m.name == "fakelib_b":
        with open(os.path.join(out, "a.pptx"), "wb") as f:
            f.write(m.fixture_bytes("test.pptx"))


@synthetic
def scn_clock(m, out):
    now = dt.datetime.now(dt.timezone.utc)
    m.record_clock("naive", now.replace(tzinfo=None, microsecond=0))
    m.record_clock("aware", now.replace(microsecond=0))
    m.record_clock("fraction", now.replace(tzinfo=None, microsecond=5))
    m.record_clock("old", dt.datetime(2001, 2, 3, 4, 5, 6))
    m.record("unnominated", now.replace(tzinfo=None, microsecond=0))


def _workbook(value):
    import io

    import xlsxwriter

    buf = io.BytesIO()
    book = xlsxwriter.Workbook(buf, {"in_memory": True})
    book.set_properties({"comments": f"pid {os.getpid()}"})
    book.add_worksheet().write(0, 0, value)
    book.close()
    return buf.getvalue()


@synthetic
def scn_generated_xlsx(m, out):
    m.attempt_workbook("blob", _workbook, 2 if m.name == "fakelib_b" else 1)


@synthetic
def scn_default_core_properties(m, out):
    prs = m.root.Presentation(m.fixture("no-core-props.pptx"))
    m.record_clock("modified", prs.core_properties.modified)
    prs.save(os.path.join(out, "saved.pptx"))


_STATE = {}


@synthetic
def scn_arm(m, out):
    _STATE["armed"] = True


@synthetic
def scn_exit_if_armed(m, out):
    if _STATE.get("armed"):
        atexit.register(os._exit, 5)


@synthetic
def scn_remove_dirs(m, out):
    import shutil

    m.fixture("minimal.pptx")
    os.chdir(os.path.dirname(out))
    shutil.rmtree(out)
    shutil.rmtree(os.path.join(os.path.dirname(out), "in"))
