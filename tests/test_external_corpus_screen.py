"""scripts/screen_external_deck.py on decks built here, run as the fetch script runs it."""

from __future__ import annotations

import io
import pathlib
import sys
import zipfile

import pptx
import pytest
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import fetch_external_corpus as corpus_script
import screen_external_deck as screener

pytestmark = pytest.mark.skipif(
    sys.platform not in ("darwin", "linux"),
    reason="the screener is refused where its memory ceiling cannot be enforced",
)

PYTHON = pathlib.Path(sys.executable)
MS = "http://schemas.microsoft.com/office"
OD = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PML = "http://schemas.openxmlformats.org/presentationml/2006/main"


def screen(path: pathlib.Path) -> dict:
    return corpus_script.screen(path, PYTHON)


def png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (2, 2)).save(out, "PNG")
    return out.getvalue()


def full_deck(path: pathlib.Path) -> pathlib.Path:
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    group = slide.shapes.add_group_shape()
    group.shapes.add_picture(io.BytesIO(png()), 0, 0)
    slide.shapes.add_table(1, 1, 0, 0, 100, 100)
    data = CategoryChartData()
    data.categories = ["a"]
    data.add_series("s", [1])
    slide.shapes.add_chart(XL_CHART_TYPE.BAR_CLUSTERED, 0, 0, 100, 100, data)
    slide.notes_slide.notes_text_frame.text = "note"
    prs.slides.add_slide(prs.slide_layouts[6])
    prs.save(path)
    return path


def test_an_ordinary_deck_is_counted(tmp_path):
    report = screen(full_deck(tmp_path / "full.pptx"))
    assert report["screen"] == {
        "result": "ok",
        "slides": 2,
        "shapes": 4,
        "charts": True,
        "tables": True,
        "pictures": True,
        "notes": True,
        "media": False,
    }
    assert report["traits"] == ["embedded_package"]
    assert report["producer"].startswith("Microsoft Macintosh PowerPoint")


def archive(path: pathlib.Path, members: dict[str, bytes | str]) -> pathlib.Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, body in members.items():
            out.writestr(name, body)
    return path


def content_types(**overrides: str) -> str:
    defaults = "".join(
        f'<Default Extension="{ext}" ContentType="{kind}"/>'
        for ext, kind in (
            ("xml", "application/xml"),
            ("mp4", "video/mp4"),
            ("wav", "audio/wav"),
            ("png", "image/png"),
        )
    )
    parts = "".join(
        f'<Override PartName="/{name.replace("__", "/")}.xml" ContentType="{kind}"/>'
        for name, kind in overrides.items()
    )
    return (
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        f"{defaults}{parts}</Types>"
    )


def rels(*rows: tuple[str, str, bool]) -> str:
    body = "".join(
        f'<Relationship Id="r{n}" Type="{kind}" Target="{target}"'
        + (' TargetMode="External"' if external else "")
        + "/>"
        for n, (kind, target, external) in enumerate(rows)
    )
    return (
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        f"{body}</Relationships>"
    )


def xml(tag: str, namespace: str) -> str:
    return f'<p:root xmlns:p="{PML}"><x:{tag} xmlns:x="{namespace}"/></p:root>'


TRAIT_CASES = {
    "video": {"ppt/media/a.mp4": b"v"},
    "audio": {"ppt/media/a.wav": b"a"},
    "linked_media": {
        "ppt/slides/_rels/slide1.xml.rels": rels((f"{OD}/video", "file:///v.mp4", True))
    },
    "ole_object": {
        "ppt/slides/_rels/slide1.xml.rels": rels((f"{OD}/oleObject", "x.bin", False))
    },
    "embedded_package": {"ppt/embeddings/Book1.xlsx": b"x"},
    "embedded_fonts": {"ppt/presentation.xml": xml("embeddedFont", PML)},
    "smartart": {
        "ppt/slides/_rels/slide1.xml.rels": rels((f"{OD}/diagramData", "d.xml", False))
    },
    "ink": {"ppt/ink/ink1.xml": xml("trace", "http://www.w3.org/2003/InkML")},
    "model_3d": {"ppt/slides/slide1.xml": xml("model3d", f"{MS}/drawing/2017/model3d")},
    "p15_p16_extensions": {
        "ppt/viewProps.xml": xml("sldGuideLst", f"{MS}/powerpoint/2012/main")
    },
    "zoom": {"ppt/slides/slide1.xml": xml("sldZm", f"{MS}/powerpoint/2016/slidezoom")},
    "morph": {"ppt/slides/slide1.xml": xml("morph", f"{MS}/powerpoint/2015/09/main")},
    "modern_comments": {
        "ppt/slides/_rels/slide1.xml.rels": rels(
            (f"{MS}/2018/10/relationships/comments", "c.xml", False)
        )
    },
    "sections": {
        "ppt/presentation.xml": xml("sectionLst", f"{MS}/powerpoint/2010/main")
    },
    "custom_xml": {"customXml/item1.xml": "<a/>"},
    "digital_signature": {"_xmlsignatures/sig1.xml": "<a/>"},
    "macros": {"ppt/vbaProject.bin": b"m"},
    "strict_ooxml": {
        "ppt/presentation.xml": '<a xmlns="http://purl.oclc.org/ooxml/presentationml/main"/>'
    },
    "large_image": {"ppt/media/big.png": bytes(range(256)) * 41_000},
}


@pytest.mark.parametrize("trait", sorted(TRAIT_CASES))
def test_a_trait_is_read_from_the_package(tmp_path, trait):
    members = {"[Content_Types].xml": content_types(), **TRAIT_CASES[trait]}
    with zipfile.ZipFile(archive(tmp_path / "t.pptx", members)) as package:
        found, unread = screener.traits(package)
    assert unread == 0
    assert trait in found
    assert set(found) <= {trait, "p15_p16_extensions"}


def test_more_than_200_slides_is_a_trait(tmp_path):
    slide = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
    for count, expected in ((200, []), (201, ["over_200_slides"])):
        names = [f"ppt__slides__slide{n}" for n in range(count)]
        members = {"[Content_Types].xml": content_types(**dict.fromkeys(names, slide))}
        members |= {name.replace("__", "/") + ".xml": "<a/>" for name in names}
        with zipfile.ZipFile(archive(tmp_path / f"{count}.pptx", members)) as package:
            assert screener.traits(package) == (expected, 0)


def test_a_part_that_does_not_parse_is_counted_not_dropped(tmp_path):
    members = {"[Content_Types].xml": content_types(), "ppt/bad.xml": "<a><b></a>"}
    with zipfile.ZipFile(archive(tmp_path / "t.pptx", members)) as package:
        assert screener.traits(package) == ([], 1)


def test_every_trait_has_a_case():
    assert set(TRAIT_CASES) | {"over_200_slides", "not_zip", "encrypted_cfb"} == set(
        screener.TRAITS
    )


def test_a_file_that_is_not_a_zip(tmp_path):
    path = tmp_path / "text.pptx"
    path.write_bytes(b"not a zip")
    report = screen(path)
    assert report["screen"] == {"result": "not_a_zip"}
    assert report["traits"] == ["not_zip"]


def test_a_password_protected_file(tmp_path):
    path = tmp_path / "locked.pptx"
    path.write_bytes(
        bytes.fromhex("d0cf11e0a1b11ae1")
        + bytes(504)
        + "EncryptedPackage".encode("utf-16-le")
    )
    assert screen(path)["traits"] == ["not_zip", "encrypted_cfb"]


def test_a_zip_that_expands_too_far_is_not_opened(tmp_path):
    members = {"[Content_Types].xml": content_types(), "ppt/zeros.xml": bytes(2**23)}
    report = screen(archive(tmp_path / "bomb.pptx", members))
    assert report["screen"]["result"] == "zip_bomb_guard"
    assert report["traits_unread"] is True


def test_a_python_pptx_error_names_no_local_path(tmp_path):
    path = archive(
        tmp_path / "template.potx",
        {
            "[Content_Types].xml": content_types(
                ppt__presentation="application/vnd.openxmlformats-officedocument."
                "presentationml.template.main+xml"
            ),
            "_rels/.rels": rels(
                (f"{OD}/officeDocument", "ppt/presentation.xml", False)
            ),
            "ppt/presentation.xml": f'<p:presentation xmlns:p="{PML}"/>',
        },
    )
    result = screen(path)["screen"]
    assert result["result"] == "python_pptx_error"
    assert result["exception"] == "ValueError"
    assert "<file>" in result["message"]
    assert str(tmp_path) not in result["message"]


@pytest.fixture
def standin(tmp_path, monkeypatch):
    def use(body: str) -> pathlib.Path:
        script = tmp_path / "standin.py"
        script.write_text(body, "utf-8")
        monkeypatch.setattr(corpus_script, "SCREENER", script)
        return tmp_path / "deck.pptx"

    return use


def test_a_screen_that_hangs_is_a_timeout(standin, monkeypatch):
    monkeypatch.setattr(corpus_script, "SCREEN_TIMEOUT", 1)
    deck = standin('print(\'{"producer": "P 1"}\', flush=True)\nwhile True: pass\n')
    report = screen(deck)
    assert report["screen"] == {"result": "timeout"}
    assert report["producer"] == "P 1"
    assert report["traits_unread"] is True


def test_a_screen_over_the_ceiling_is_memory(standin, monkeypatch):
    monkeypatch.setenv("RUSTY_PPTX_MEMORY_MB", "100")
    deck = standin("import time\nheld = b'x' * (300 * 2**20)\ntime.sleep(30)\n")
    assert screen(deck)["screen"] == {"result": "memory"}


def test_a_screener_that_fails_is_not_recorded_as_an_outcome(standin):
    deck = standin("raise SystemExit('broken screener')\n")
    with pytest.raises(corpus_script.CorpusError, match="broken screener"):
        screen(deck)
