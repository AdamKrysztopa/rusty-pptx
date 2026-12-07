"""`PartFactory.part_type_for` overrides: the classes python-pptx picks, opened natively."""

from __future__ import annotations

import io

import pytest

from tests.oracle.canon import compare

from .opcsupport import REPO, entries_of, native, outcome, raw_zip, zip_members

UP = REPO / "tests" / "corpus" / "upstream"
SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
MASTER = "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
THEME = "application/vnd.openxmlformats-officedocument.theme+xml"


def upstream(data: bytes, overrides: dict[str, str]):
    from pptx.opc.package import Part, PartFactory, XmlPart
    from pptx.package import Package

    loads: list[str] = []

    def recording(base):
        class Recording(base):
            @classmethod
            def load(cls, partname, content_type, package, blob):
                part = super().load(partname, content_type, package, blob)
                loads.append(str(partname))
                return part

        return Recording

    saved = dict(PartFactory.part_type_for)
    try:
        for ct, cls in overrides.items():
            PartFactory.part_type_for[ct] = recording(
                XmlPart if cls == "XmlPart" else Part
            )

        def run():
            out = io.BytesIO()
            Package.open(io.BytesIO(data)).save(out)
            return out.getvalue()

        return outcome(run), loads
    finally:
        PartFactory.part_type_for.clear()
        PartFactory.part_type_for.update(saved)


def malformed(name: str, src: bytes) -> bytes:
    return raw_zip(
        [{**e, "data": b"<broken"} if e["name"] == name else e for e in entries_of(src)]
    )


DECK = (UP / "sld-slides.pptx").read_bytes()
CASES = {
    "slide as plain Part": (DECK, {SLIDE: "Part"}),
    "malformed slide as plain Part": (
        malformed("ppt/slides/slide1.xml", DECK),
        {SLIDE: "Part"},
    ),
    "slide as custom XmlPart": (DECK, {SLIDE: "XmlPart"}),
    "malformed slide as custom XmlPart": (
        malformed("ppt/slides/slide1.xml", DECK),
        {SLIDE: "XmlPart"},
    ),
    "master as Part, theme as XmlPart": (DECK, {MASTER: "Part", THEME: "XmlPart"}),
    "malformed theme as XmlPart": (
        malformed("ppt/theme/theme1.xml", DECK),
        {THEME: "XmlPart"},
    ),
}


@pytest.mark.parametrize("label", sorted(CASES))
def test_registry_overrides_like_upstream(label):
    data, overrides = CASES[label]
    want, want_loads = upstream(data, overrides)
    got = outcome(native()._pkg_roundtrip_registry, data, list(overrides.items()))
    if want[0] == "raised":
        assert got == want
        return
    assert got[0] == "ok", got
    saved, loads = got[1]
    assert loads == want_loads
    assert compare(want[1], saved) == []
    assert zip_members(saved) == zip_members(want[1])
