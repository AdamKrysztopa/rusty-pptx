"""The lxml and Pillow classes python-pptx lets through are those packages' own in rusty_pptx.

Class identity can only be compared inside one process, so these run python-pptx 1.0.2 and
rusty_pptx side by side. rusty_pptx depends on neither package: without them it raises the
same-named stand-ins of `rusty_pptx._foreign`, which a child process with both blocked checks.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap
import warnings

import PIL
import PIL.Image
import PIL.TiffImagePlugin
import pptx
import pptx.oxml
import pptx.parts.image
import pytest
import rusty_pptx
import rusty_pptx.oxml
import rusty_pptx.parts.image
from lxml import etree

from tests.oracle import images

SIDES = (pptx, rusty_pptx)
BAD_XML = (
    b"<a><b></a>",
    b"",
    b"not xml",
    b"<a x=1/>",
    b"<a>&foo;</a>",
    b"<a>" + b"<b>" * 300,
    b"<?xml version='1.0' encoding='nope'?><a/>",
    b"<a>\n  <b c='1' c='2'/>\n</a>",
    b"<p:a/><b/>",
    "<a>é<b></a>",
)


def raised(call, *args):
    try:
        call(*args)
    except BaseException as error:  # noqa: BLE001
        return error
    raise AssertionError(f"{call!r} raised nothing")


def xml_error_facts(error):
    last = error.error_log.last_error
    return (
        error.args,
        str(error),
        error.msg,
        error.code,
        error.lineno,
        error.offset,
        error.position,
        error.filename,
        (last.type, last.type_name, last.domain_name, last.line, last.column),
        last.message,
    )


@pytest.mark.parametrize("blob", BAD_XML, ids=repr)
def test_a_parse_error_is_lxmls_own(blob):
    upstream, ours = (raised(side.oxml.parse_xml, blob) for side in SIDES)
    assert type(upstream) is etree.XMLSyntaxError
    assert type(ours) is etree.XMLSyntaxError
    assert xml_error_facts(ours) == xml_error_facts(upstream)


def test_a_parse_error_of_a_package_part_is_lxmls_own(tmp_path):
    import io
    import zipfile

    buffer = io.BytesIO()
    pptx.Presentation().save(buffer)
    path = tmp_path / "broken.pptx"
    with zipfile.ZipFile(buffer) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            blob = source.read(name)
            if name == "ppt/presentation.xml":
                blob = blob[:-20]
            target.writestr(name, blob)
    upstream, ours = (raised(side.Presentation, str(path)) for side in SIDES)
    assert type(upstream) is etree.XMLSyntaxError
    assert type(ours) is etree.XMLSyntaxError
    assert xml_error_facts(ours) == xml_error_facts(upstream)


def test_an_xpath_error_is_lxmls_own():
    upstream, ours = (
        raised(side.oxml.parse_xml(b"<a/>").xpath, "//[") for side in SIDES
    )
    assert type(upstream) is etree.XPathEvalError
    assert type(ours) is etree.XPathEvalError
    assert str(ours) == str(upstream)


def size_of(side, blob):
    return side.parts.image.Image.from_blob(blob).size


def test_an_unidentified_image_is_pillows_error():
    upstream, ours = (raised(size_of, side, b"junk") for side in SIDES)
    assert type(upstream) is PIL.UnidentifiedImageError
    assert type(ours) is PIL.UnidentifiedImageError


def test_a_decompression_bomb_is_pillows_error():
    blob = images.png_header(20000, 20000)
    upstream, ours = (raised(size_of, side, blob) for side in SIDES)
    assert type(upstream) is PIL.Image.DecompressionBombError
    assert type(ours) is PIL.Image.DecompressionBombError
    assert ours.args == upstream.args


def test_a_bomb_warning_filter_naming_pillows_class_applies():
    blob = images.png_header(10000, 10000)
    for side in SIDES:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            size_of(side, blob)
        assert [w.category for w in caught] == [PIL.Image.DecompressionBombWarning]
        with warnings.catch_warnings():
            warnings.filterwarnings(
                "error", category=PIL.Image.DecompressionBombWarning
            )
            with pytest.raises(PIL.Image.DecompressionBombWarning):
                size_of(side, blob)


def exif_jpeg():
    return images.jpeg(
        jfif=None, exif=b"Exif\x00\x00" + images.tiff(1, 1, dpi=(300, 200))
    )


@pytest.mark.parametrize(
    "blob",
    [images.tiff(3, 4, dpi=(150, 200)), exif_jpeg()],
    ids=["tiff", "jpeg-exif"],
)
def test_a_raw_dpi_rational_is_pillows_class(blob):
    upstream, ours = (
        side.parts.image.Image.from_blob(blob)._pil_props[2] for side in SIDES
    )
    upstream = upstream if isinstance(upstream, tuple) else (upstream,)
    ours = ours if isinstance(ours, tuple) else (ours,)
    assert [type(v) for v in ours] == [type(v) for v in upstream]
    assert PIL.TiffImagePlugin.IFDRational in {type(v) for v in upstream}
    assert [repr(v) for v in ours] == [repr(v) for v in upstream]


def child(script):
    done = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(script)],
        capture_output=True,
        check=False,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout.split()


def test_neither_package_is_imported_until_a_class_of_it_is_needed():
    found = child("""
        import io, sys
        import rusty_pptx
        from rusty_pptx.parts.image import Image
        from rusty_pptx.oxml import parse_xml

        def loaded():
            return sorted({n.split(".")[0] for n in sys.modules} & {"lxml", "PIL"})

        deck = rusty_pptx.Presentation()
        deck.slides.add_slide(deck.slide_layouts[6])
        deck.save(io.BytesIO())
        parse_xml(b"<a/>")
        print(loaded() or "none")
        try:
            Image.from_blob(b"junk").size
        except OSError as error:
            print(type(error).__module__, loaded())
    """)
    assert found == ["none", "PIL", "['PIL']"]


def test_without_the_packages_the_stand_ins_are_raised():
    found = child("""
        import sys, warnings
        sys.modules["lxml"] = sys.modules["PIL"] = None
        from rusty_pptx.parts.image import Image
        from rusty_pptx.oxml import parse_xml
        sys.path.insert(0, ".")
        from tests.oracle import images

        def show(call):
            try:
                call()
            except BaseException as error:
                cls = type(error)
                print(cls.__module__, cls.__name__, cls.__mro__[1].__name__)

        show(lambda: parse_xml(b"<a>"))
        show(lambda: parse_xml(b"<a/>").xpath("//["))
        show(lambda: Image.from_blob(b"junk").size)
        show(lambda: Image.from_blob(images.png_header(20000, 20000)).size)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            show(lambda: Image.from_blob(images.png_header(10000, 10000)).size)
        raw = Image.from_blob(images.tiff(3, 4, dpi=(150, 200)))._pil_props[2][0]
        show(lambda: parse_xml(b"<a>"))
        print(type(raw).__module__, type(raw).__name__, repr(raw))
    """)
    stand_in = "rusty_pptx._foreign"
    syntax = [stand_in, "XMLSyntaxError", "SyntaxError"]
    assert found == [
        *syntax,
        stand_in,
        "XPathEvalError",
        "Exception",
        stand_in,
        "UnidentifiedImageError",
        "OSError",
        stand_in,
        "DecompressionBombError",
        "Exception",
        stand_in,
        "DecompressionBombWarning",
        "RuntimeWarning",
        *syntax,
        stand_in,
        "IFDRational",
        "150.0",
    ]


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
@pytest.mark.parametrize("poison", [False, True])
@pytest.mark.parametrize(
    "xml, expression, expected",
    [
        (b"<a/>", "//[", (1207, "XPATH_EXPR_ERROR", "XPATH", "Invalid expression")),
        (
            b"<a><b/></a>",
            "//b[unknown()]",
            (1209, "XPATH_UNKNOWN_FUNC_ERROR", "XPATH", "Unregistered function"),
        ),
    ],
)
def test_xpath_error_log_is_local_to_the_operation(
    lib, poison, xml, expression, expected
):
    code = f"""
import importlib
from lxml import etree
if {poison!r}:
    try: etree.fromstring(b"<a><b></a>")
    except etree.XMLSyntaxError: pass
try: importlib.import_module({lib!r} + ".oxml").parse_xml({xml!r}).xpath({expression!r})
except etree.XPathEvalError as error:
    assert [(x.type, x.type_name, x.domain_name, x.message) for x in error.error_log] == [{expected!r}]
else: raise AssertionError("no XPath error")
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("lib", ["pptx", "rusty_pptx"])
def test_xpath_log_uses_ancestor_document_context(lib):
    code = f"""
import importlib
from lxml import etree
try:
    etree.fromstring(b"<x><y></x>")
except etree.XMLSyntaxError:
    pass
root = importlib.import_module({lib!r} + ".oxml").parse_xml(b"<a><b/><c/></a>")
try:
    root[1].xpath("//b[unknown()]")
except etree.XPathEvalError as error:
    assert [(x.type, x.message) for x in error.error_log] == [(1209, "Unregistered function")]
else:
    raise AssertionError("no XPath error")
"""
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
