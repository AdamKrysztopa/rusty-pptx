import hashlib
import pathlib

import pptx.media

ROOT = pathlib.Path(__file__).resolve().parents[1]
CORE = ROOT / "crates" / "rusty-pptx-core" / "templates"
PYTHON = ROOT / "python" / "rusty_pptx" / "templates"
ICONS = ("docx-icon.emf", "generic-icon.emf", "pptx-icon.emf", "xlsx-icon.emf")


def test_speaker_png_is_the_upstream_default_poster():
    blob = (CORE / "speaker.png").read_bytes()
    assert (
        hashlib.sha1(blob).hexdigest()
        == hashlib.sha1(pptx.media.SPEAKER_IMAGE_BYTES).hexdigest()
    )


def test_icons_shipped_with_the_package_are_the_cores_and_upstreams():
    upstream = pathlib.Path(pptx.__file__).parent / "templates"
    for name in ICONS:
        assert (
            (PYTHON / name).read_bytes()
            == (CORE / name).read_bytes()
            == (upstream / name).read_bytes()
        )
