"""Every core `Error` variant reaches Python as the class python-pptx raises, lxml's and Pillow's
own classes included; Python exceptions raised inside callbacks come back unchanged; a Rust panic
stays a Python exception."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import textwrap
import zipfile

import pytest
from lxml import etree
from PIL import UnidentifiedImageError as PillowUnidentifiedImageError

from tests.binding_support import native

pytestmark = pytest.mark.hooks


def raised(variant, **kwargs):
    with pytest.raises(BaseException) as info:
        native()._raise_for_test(variant, **kwargs)
    return info.value


def builtin_bases(cls):
    return [c for c in cls.__mro__ if c.__module__ == "builtins"]


def lxml_error(data: bytes) -> etree.XMLSyntaxError:
    with pytest.raises(etree.XMLSyntaxError) as info:
        etree.fromstring(data)
    return info.value


def check_package_not_found(exc):
    from rusty_pptx.exc import PackageNotFoundError

    assert type(exc) is PackageNotFoundError
    assert exc.args == ("Package not found at 'x.pptx'",)


def check_invalid_xml(exc):
    from rusty_pptx.exc import InvalidXmlError

    assert type(exc) is InvalidXmlError
    assert str(exc) == "bad value"


def check_xml_syntax(exc):
    from rusty_pptx.exc import PythonPptxError

    want = lxml_error(b"<a><b></a>")
    assert type(exc).__name__ == "XMLSyntaxError"
    assert builtin_bases(type(exc)) == builtin_bases(type(want))
    assert not isinstance(exc, PythonPptxError)
    for attr in ("args", "msg", "lineno", "offset", "position", "filename"):
        assert getattr(exc, attr) == getattr(want, attr), attr
    assert str(exc) == str(want)


def check_unidentified_image(exc):
    from rusty_pptx.exc import PythonPptxError

    assert type(exc).__name__ == "UnidentifiedImageError"
    assert builtin_bases(type(exc)) == builtin_bases(PillowUnidentifiedImageError)
    assert not isinstance(exc, PythonPptxError)
    assert str(exc) == "cannot identify image file"


def check_xpath_eval(exc):
    from rusty_pptx.exc import PythonPptxError

    assert type(exc).__name__ == "XPathEvalError"
    assert builtin_bases(type(exc)) == builtin_bases(etree.XPathEvalError)
    assert not isinstance(exc, PythonPptxError)
    assert str(exc) == "Invalid expression"


def check_bad_zip(exc):
    assert type(exc) is zipfile.BadZipFile
    assert str(exc) == "File is not a zip file"


def check_file_not_found(exc):
    missing = "/nonexistent/rusty-pptx/x.pptx"
    with pytest.raises(FileNotFoundError) as info, open(missing, "rb"):
        pass
    want = info.value
    assert type(exc) is FileNotFoundError
    for attr in ("args", "errno", "strerror", "filename"):
        assert getattr(exc, attr) == getattr(want, attr), attr
    assert str(exc) == str(want)


SIMPLE = {
    "Value": ValueError,
    "Key": KeyError,
    "Index": IndexError,
    "Type": TypeError,
    "Attribute": AttributeError,
    "NotImplemented": NotImplementedError,
    "Syntax": SyntaxError,
    "Overflow": OverflowError,
    "Runtime": RuntimeError,
    "Eof": EOFError,
}


def check_simple(variant):
    def check(exc):
        assert type(exc) is SIMPLE[variant]
        assert exc.args == ("some message",)

    return check


def check_io(exc):
    want = OSError(errno.EACCES, os.strerror(errno.EACCES))
    assert type(exc) is type(want) is PermissionError
    assert exc.args == want.args and exc.errno == want.errno


def check_zlib(exc):
    import zlib

    assert type(exc) is zlib.error
    assert str(exc) == "Error -3 while decompressing data: invalid block type"


def check_lzma(exc):
    import lzma

    assert type(exc) is lzma.LZMAError
    assert str(exc) == "Corrupt input data"


def check_unicode_decode(exc):
    want = None
    try:
        b"ab\xffc".decode("utf-8")
    except UnicodeDecodeError as e:
        want = e
    assert type(exc) is UnicodeDecodeError
    assert (exc.encoding, exc.object, exc.start, exc.end, exc.reason) == (
        want.encoding,
        want.object,
        want.start,
        want.end,
        want.reason,
    )
    assert str(exc) == str(want)


def check_zstd(exc):
    if sys.version_info < (3, 14):
        assert isinstance(exc, ImportError)
        return
    from compression import zstd

    assert type(exc) is zstd.ZstdError
    assert str(exc) == "Unable to decompress Zstandard data: Unknown frame descriptor"


class Part:
    blob = property(lambda self: b"")


def check_no_setter(exc):
    try:
        Part().blob = b"x"
    except AttributeError as e:
        want = e
    assert type(exc) is AttributeError
    assert str(exc) == str(want)


def check_no_element_attribute(exc):
    element = etree.Element("r")
    with pytest.raises(AttributeError) as expected:
        element.unknown = None
    assert type(exc) is AttributeError
    assert str(exc) == str(expected.value)
    if sys.version_info >= (3, 10):
        # lxml's own error names the attribute from CPython 3.12 on; on 3.10 and 3.11 it is None.
        assert exc.name == expected.value.name
        assert exc.obj is None


def check_memory(exc):
    assert type(exc) is MemoryError
    assert exc.args == ()


def check_assertion(exc):
    assert type(exc) is AssertionError
    assert exc.args == ()


def check_int_text(exc):
    assert type(exc) is ValueError
    assert str(exc).startswith("Exceeds the limit (4300")


def check_external(exc):
    assert type(exc) is RuntimeError
    assert str(exc) == "a foreign error"


CASES = {
    "PackageNotFound": (
        {"msg": "Package not found at 'x.pptx'"},
        check_package_not_found,
    ),
    "InvalidXml": ({"msg": "bad value"}, check_invalid_xml),
    "XmlSyntax": (
        {
            "msg": "Opening and ending tag mismatch: b line 1 and a",
            "line": 1,
            "col": 11,
        },
        check_xml_syntax,
    ),
    "UnidentifiedImage": (
        {"msg": "cannot identify image file"},
        check_unidentified_image,
    ),
    "BadZip": ({"msg": "File is not a zip file"}, check_bad_zip),
    "FileNotFound": ({"msg": "/nonexistent/rusty-pptx/x.pptx"}, check_file_not_found),
    **{v: ({"msg": "some message"}, check_simple(v)) for v in SIMPLE},
    "Io": ({"errno": errno.EACCES}, check_io),
    "External": ({"msg": "a foreign error"}, check_external),
    "Memory": ({}, check_memory),
    "Assertion": ({}, check_assertion),
    # an int past the interpreter's limit: the text of the error is CPython's own
    "IntText": ({"msg": "1" + "0" * 5000}, check_int_text),
    "XPathEval": ({"msg": "Invalid expression"}, check_xpath_eval),
    "Zlib": (
        {"msg": "Error -3 while decompressing data: invalid block type"},
        check_zlib,
    ),
    "Lzma": ({"msg": "Corrupt input data"}, check_lzma),
    "Zstd": (
        {"msg": "Unable to decompress Zstandard data: Unknown frame descriptor"},
        check_zstd,
    ),
    # the attribute name rides on msg; the class is `Part`
    "NoSetter": ({"msg": "blob"}, check_no_setter),
    "NoElementAttribute": ({"msg": "unknown"}, check_no_element_attribute),
    # object, start and end ride on msg, line and col
    "UnicodeDecode": ({"msg": "ab\xffc", "line": 2, "col": 3}, check_unicode_decode),
}


def test_empty_eof_error_has_no_args():
    exc = raised("Eof", msg="")
    assert type(exc) is EOFError and exc.args == ()


def test_every_variant_maps():
    assert sorted(native()._error_variants_for_test()) == sorted(CASES)
    for variant, (kwargs, check) in CASES.items():
        check(raised(variant, **kwargs))


@pytest.mark.parametrize(
    "kind, cls",
    [
        ("NotFound", FileNotFoundError),
        ("PermissionDenied", PermissionError),
        ("UnexpectedEof", OSError),
        ("Other", OSError),
    ],
)
def test_io_error_without_errno_maps_by_kind(kind, cls):
    assert type(raised("Io", msg=kind)) is cls


def test_external_python_exception_is_restored():
    original = LookupError("from a callback")
    assert raised("External", exc=original) is original


def test_the_installed_packages_classes_are_raised_not_the_stand_ins():
    from rusty_pptx import _foreign

    assert _foreign.XMLSyntaxError is not etree.XMLSyntaxError
    assert _foreign.UnidentifiedImageError is not PillowUnidentifiedImageError
    error = raised("XmlSyntax", msg="m", line=1, col=1)
    assert type(error) is etree.XMLSyntaxError and error.code == 1
    assert type(raised("UnidentifiedImage", msg="m")) is PillowUnidentifiedImageError
    assert type(raised("XPathEval", msg="m")) is etree.XPathEvalError


class Boom(Exception):
    pass


class RaisingStream:
    def __init__(self):
        self.error = Boom("read failed")

    def read(self, n):
        raise self.error


class ChunkedStream:
    def __init__(self, data: bytes, chunk: int):
        self.data, self.chunk = data, chunk

    def read(self, n):
        out, self.data = (
            self.data[: min(n, self.chunk)],
            self.data[min(n, self.chunk) :],
        )
        return out


def test_callback_exception_propagates():
    stream = RaisingStream()
    with pytest.raises(Boom) as info:
        native()._read_for_test(stream)
    assert info.value is stream.error
    assert info.value.__traceback__ is not None
    assert any(f.name == "read" for f in info.traceback)


def test_callback_stream_reads_all_data():
    data = bytes(range(256)) * 300
    assert native()._read_for_test(ChunkedStream(data, 1000)) == data


def test_callback_may_return_bytearray():
    data = bytes(range(256)) * 10

    class Stream(ChunkedStream):
        def read(self, n):
            return bytearray(super().read(n))

    assert native()._read_for_test(Stream(data, 100)) == data


@pytest.mark.parametrize("value", ["text", memoryview(b"x"), [1]])
def test_callback_returning_other_types_raises_type_error(value):
    class Bad:
        def read(self, n):
            return value

    with pytest.raises(TypeError, match="a bytes-like object is required"):
        native()._read_for_test(Bad())


def test_panic_contained():
    script = textwrap.dedent(
        """
        from rusty_pptx import _native
        try:
            _native._panic_for_test("deliberate")
        except BaseException as exc:
            print(type(exc).__name__, exc)
        print("alive", _native.__version__)
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    assert lines[0] == "PanicException deliberate"
    assert lines[1].startswith("alive ")
