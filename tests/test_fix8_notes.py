import importlib
import sys

import pptx
import pytest
import rusty_pptx


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
@pytest.mark.parametrize("target", ["slide", "master"])
def test_notes_factory_runs_inside_the_relationship_exception(
    library, target, monkeypatch
):
    prs = library.Presentation()
    caught = KeyError("missing notes relationship")
    seen = []

    def missing(reltype):
        raise caught

    def factory(*args):
        seen.append(sys.exc_info()[1])
        try:
            raise LookupError("factory lookup")
        except LookupError as inner:
            seen.append(inner)
            raise ValueError("factory failed") from None

    if target == "slide":
        part = prs.slides.add_slide(prs.slide_layouts[0]).part
        monkeypatch.setattr(part, "part_related_by", missing)
        monkeypatch.setattr(part, "_add_notes_slide_part", factory)
        attr = "notes_slide"
    else:
        part = prs.part
        module = importlib.import_module(f"{library.__name__}.parts.slide")
        monkeypatch.setattr(part, "part_related_by", missing)
        monkeypatch.setattr(
            module.NotesMasterPart, "create_default", staticmethod(factory)
        )
        attr = "notes_master_part"

    with pytest.raises(ValueError, match="factory failed") as raised:
        getattr(part, attr)

    assert seen[0] is caught
    assert raised.value.__context__ is seen[1]
    assert seen[1].__context__ is caught
    assert sys.exc_info() == (None, None, None)


@pytest.mark.parametrize("library", [pptx, rusty_pptx])
def test_notes_master_uses_the_factory_from_the_presentation_parts_module(
    library, monkeypatch
):
    prs = library.Presentation()
    module = importlib.import_module(f"{library.__name__}.parts.presentation")
    calls = []

    class Replacement:
        @staticmethod
        def create_default(package):
            calls.append(package)
            raise LookupError("replacement notes factory")

    monkeypatch.setattr(module, "NotesMasterPart", Replacement, raising=False)

    with pytest.raises(LookupError, match="replacement notes factory"):
        _ = prs.part.notes_master_part
    assert calls == [prs.part.package]
