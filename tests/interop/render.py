"""Render a deck to PNG pages through LibreOffice and poppler, and measure how far renders differ."""

from __future__ import annotations

import pathlib
import subprocess
import sys

from PIL import Image, ImageChops

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

import validate_artifacts as va

DPI = 50
CHANNEL_TOLERANCE = 8
"""A pixel differs when any colour channel is further apart than this (of 255)."""
MAX_DIFFERING_SHARE = 0.001
"""A page passes when at most this share of its pixels differ."""
CONVERT_TIMEOUT = 180


def tool_versions() -> dict[str, str]:
    def first_line(*cmd: str) -> str:
        done = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return (done.stdout + done.stderr).strip().splitlines()[0]

    return {
        "libreoffice": first_line(va.find_soffice(), "--version"),
        "pdftoppm": first_line("pdftoppm", "-v"),
        "pillow": Image.__version__,
    }


def render(deck: pathlib.Path, root: pathlib.Path) -> list[pathlib.Path]:
    """The PNG pages of `deck`, converted in a profile and outdir of their own under `root`."""
    (root / "lo").mkdir(parents=True)
    pdf, problems = va.convert_pdf(
        deck, va.find_soffice(), CONVERT_TIMEOUT, root / "lo"
    )
    if pdf is None:
        raise RuntimeError(f"{deck.name}: {problems}")
    subprocess.run(
        ["pdftoppm", "-png", "-r", str(DPI), str(pdf), str(root / "page")],
        check=True,
        timeout=CONVERT_TIMEOUT,
    )
    pages = sorted(root.glob("page-*.png"))
    if not pages:
        raise RuntimeError(f"{deck.name}: pdftoppm wrote no page")
    return pages


def differing_share(a: pathlib.Path, b: pathlib.Path) -> float:
    """Share of pixels whose colour differs by more than CHANNEL_TOLERANCE; 1.0 for another size."""
    with Image.open(a) as first, Image.open(b) as second:
        if first.size != second.size:
            return 1.0
        gap = ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
        red, green, blue = gap.split()
        worst = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = worst.histogram()
    return sum(histogram[CHANNEL_TOLERANCE + 1 :]) / sum(histogram)


def compare(
    oracle: list[pathlib.Path], candidate: list[pathlib.Path]
) -> tuple[list[float], list[str]]:
    """(differing share per page, problems)."""
    if not oracle or not candidate:
        return [], [f"no page rendered ({len(oracle)} and {len(candidate)})"]
    if len(oracle) != len(candidate):
        return [], [
            f"{len(oracle)} page(s) on python-pptx, {len(candidate)} on rusty_pptx"
        ]
    shares = [differing_share(a, b) for a, b in zip(oracle, candidate)]
    problems = [
        f"page {n}: {share:.4%} of the pixels differ, limit {MAX_DIFFERING_SHARE:.2%}"
        for n, share in enumerate(shares, 1)
        if share > MAX_DIFFERING_SHARE
    ]
    return shares, problems
