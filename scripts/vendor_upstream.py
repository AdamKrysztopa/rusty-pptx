#!/usr/bin/env python3
"""Vendor pinned upstream assets (python-pptx 1.0.2 sdist, fonts) and write the manifest.

Every download is verified against a pinned sha256 before it is read. Archives are
unpacked with the tarfile ``data`` filter into a throwaway directory and nothing in
them is executed. Re-running with nothing to change prints ``up to date``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

PPTX_VERSION = "1.0.2"
SDIST_URL = (
    "https://files.pythonhosted.org/packages/52/a9/"
    "0c0db8d37b2b8a645666f7fd8accea4c6224e013c42b1d5c17c93590cd06/"
    "python_pptx-1.0.2.tar.gz"
)
SDIST_SHA256 = "479a8af0eaf0f0d76b6f00b0887732874ad2e3188230315290cd1f9dd9cc7095"
SDIST_ROOT = "python_pptx-1.0.2"
SDIST_LABEL = f"python-pptx-{PPTX_VERSION} sdist"

MANIFEST = "tests/corpus/manifest.toml"
EXTERNAL = pathlib.Path(__file__).resolve().parent.parent / (
    "tests/corpus/external/manifest.toml"
)
# external-corpus id -> why the repository keeps a copy
REAL_DECKS = {
    "poi/test-data/slideshow/60810.pptx": "FAST deck: hidden slides, sections, SmartArt",
    "poi/test-data/slideshow/bug65551.pptx": "FAST deck: empty sections",
    "libreoffice/sd/qa/unit/data/pptx/hidden_group_shape.pptx": "FAST deck: hidden group",
    "libreoffice/sd/qa/unit/data/pptx/Bar_List.pptx": "FAST deck: reordered SmartArt",
    "poi/test-data/slideshow/layouts.pptx": "FAST deck: inherited bullets",
    "libreoffice/sd/qa/unit/data/pptx/tdf173712-liststyle.pptx": "FAST deck: list styles",
    "libreoffice/sd/qa/unit/data/pptx/NumberedList-12ab-ab-34.pptx": "FAST deck: numbering",
}
PRIVATE_FONT = "calibriz.ttf"
PRIVATE_COPY = f"tests/private/{PRIVATE_FONT}"

GOOGLE_FONTS = (
    "https://raw.githubusercontent.com/google/fonts/"
    "cc5661d43cd4f9aad5567033a8e15ca28dc35c86/ofl"
)
NOTO = (
    "https://raw.githubusercontent.com/notofonts/notofonts.github.io/"
    "ebbf5a34c2aaac39770e02d24afcfe9a8ad55e3e/fonts/NotoSans/hinted/ttf"
)
DEJAVU_URL = (
    "https://github.com/dejavu-fonts/dejavu-fonts/releases/download/"
    "version_2_37/dejavu-fonts-ttf-2.37.tar.bz2"
)
DEJAVU_SHA256 = "fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7"
DEJAVU_ROOT = "dejavu-fonts-ttf-2.37"

MEDIA_SUFFIXES = frozenset(
    {".png", ".jpeg", ".jpg", ".gif", ".bmp", ".tif", ".tiff", ".wmf", ".emf"}
    | {".eps", ".mp4", ".ttf"}
)
FIXTURE_DIRS = ("features/steps/test_files/", "tests/test_files/")
UNVERIFIED_LICENCE = "unverified: shipped in python-pptx 1.0.2 MIT sdist"

OFL = "OFL-1.1"
DEJAVU_LICENCE = "Bitstream-Vera"


@dataclass(frozen=True)
class Download:
    name: str
    url: str
    sha256: str


@dataclass(frozen=True)
class Asset:
    path: str
    src: pathlib.Path
    source: str
    licence: str
    redistribution: str
    purpose: str


CARLITO = {
    "Regular": "f6418f708baede9789daef5d458c0f53d2a888af9820e8062934e504fedc6595",
    "Bold": "bb5d20f79b82599ec72983597437373a80f2d2085fa91fc144fd74e876a594db",
    "Italic": "0b019225e58d702bfedcbd35c21696769f8ee115cb6343f84c2f240312450d1c",
    "BoldItalic": "b32928186c119599e03ca6a1ffc680fdcb7fac95772f4b95d989cf6cd3861517",
}
CARLITO_OFL = "58402f82a7c332a700294988fe7554fbb0a63a8d27ccc1ee3bbc640311990a00"
NOTO_SANS = {
    "Regular": "478c558ea716033cd60c03438f628dfa75694dcf6b5f6d505a2f05fd2b4f3823",
    "Bold": "1df075a380fc7cb898acf64c1f7b3b4dd780de3caa860178bf929de35817a913",
    "Italic": "467e3f89eeca4108bb8710a2b9e0cf2281ac56d5b0609211a83776d0505eecb5",
    "BoldItalic": "1b602a9d6353be42c91df097a4857b69fa2696f26703d7a33b54a15d87c2622c",
}
NOTO_OFL = "cee9892f9f0cc8fe882c9e9537ee6a89621d86ee7ceaf70b02e2b2b1c25c061a"
DEJAVU_SANS = {
    "DejaVuSans": "7da195a74c55bef988d0d48f9508bd5d849425c1770dba5d7bfc6ce9ed848954",
    "DejaVuSans-Bold": (
        "e6476c1b80502924294eed40894c5b18e06c181444ca953e5334262df9c27724"
    ),
    "DejaVuSans-Oblique": (
        "4af75fa16ee6d3ad43e1ecec41862c24954af26a55c6bb1ebb27bd486a50f5f4"
    ),
    "DejaVuSans-BoldOblique": (
        "eb436dca0c2594b73d8b603b892e374fdfd8d885d25ffb4f18df4c4c0b49e50f"
    ),
}
DEJAVU_LICENCE_SHA256 = (
    "7a083b136e64d064794c3419751e5c7dd10d2f64c108fe5ba161eae5e5958a93"
)


class VendorError(Exception):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def cache_dir() -> pathlib.Path:
    override = os.environ.get("RUSTY_PPTX_VENDOR_CACHE")
    base = pathlib.Path(override) if override else None
    return base or pathlib.Path.home() / ".cache" / "rusty-pptx-vendor"


def fetch(item: Download) -> pathlib.Path:
    cache = cache_dir()
    cached = cache / item.sha256
    if cached.is_file():
        if digest(cached.read_bytes()) == item.sha256:
            return cached
        cached.unlink()
    request = urllib.request.Request(item.url, headers={"User-Agent": "vendor-script"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    if digest(data) != item.sha256:
        raise VendorError(
            f"{item.name}: sha256 of {item.url} is {digest(data)}, pinned {item.sha256}"
        )
    cache.mkdir(parents=True, exist_ok=True)
    partial = cache / f"{item.sha256}.part"
    partial.write_bytes(data)
    partial.replace(cached)
    return cached


EXTRACT_FILTER = {"filter": "data"} if hasattr(tarfile, "data_filter") else {}


def unpack(archive: pathlib.Path, dest: pathlib.Path, members: list[str] | None = None):
    with tarfile.open(archive) as tar:
        chosen = None if members is None else [tar.getmember(m) for m in members]
        tar.extractall(dest, members=chosen, **EXTRACT_FILTER)


def sdist_purpose(rel: str) -> str:
    if rel.startswith("features/steps/test_files/"):
        return "upstream behave fixture"
    if rel.startswith("features/steps/"):
        return "upstream behave step definitions"
    if rel.endswith(".feature"):
        return "upstream behave scenario"
    if rel.startswith("features/"):
        return "upstream behave support file"
    if rel.startswith("tests/test_files/"):
        return "upstream unit-test fixture"
    if rel.startswith("tests/"):
        return "upstream unit-test source"
    if rel.startswith("src/pptx/templates/"):
        return "runtime template asset"
    return "python-pptx MIT notice"


def sdist_assets(tree: pathlib.Path) -> list[Asset]:
    assets: list[Asset] = []
    pptx_licence = "MIT"

    def add(dest: str, rel: str, purpose: str, private: bool = False) -> None:
        media = (
            rel.startswith(FIXTURE_DIRS)
            and pathlib.PurePosixPath(rel).suffix.lower() in MEDIA_SUFFIXES
        )
        licence = pptx_licence
        redistribution = "public"
        if private:
            licence = "Microsoft font EULA (proprietary)"
            redistribution = "private-lane"
        elif media:
            licence = UNVERIFIED_LICENCE
            redistribution = "unverified"
        assets.append(
            Asset(
                path=dest,
                src=tree / SDIST_ROOT / rel,
                source=f"{SDIST_LABEL}:{SDIST_ROOT}/{rel}",
                licence=licence,
                redistribution=redistribution,
                purpose=purpose,
            )
        )

    root = tree / SDIST_ROOT
    for src in sorted(p for p in root.rglob("*") if p.is_file()):
        rel = src.relative_to(root).as_posix()
        parts = rel.split("/")
        private = parts[-1] == PRIVATE_FONT
        purpose = sdist_purpose(rel)
        if parts[0] == "features" and parts[1] != "_scratch":
            add(rel, rel, purpose, private)
            in_files = parts[:3] == ["features", "steps", "test_files"]
            if in_files and len(parts) == 4 and parts[3].endswith((".pptx", ".pptm")):
                add(f"tests/corpus/upstream/{parts[3]}", rel, "parity corpus deck")
        elif parts[0] == "tests":
            add(f"tests/upstream_unit/src/{'/'.join(parts[1:])}", rel, purpose, private)
            if rel == "tests/test_files/no-core-props.pptx":
                add(
                    rel,
                    rel,
                    "behave helpers reach it through ../../tests/test_files",
                )
        elif rel.startswith("src/pptx/templates/"):
            add(f"crates/rusty-pptx-core/templates/{parts[-1]}", rel, purpose)
            if parts[-1] == "default.pptx":
                add(f"python/rusty_pptx/templates/{parts[-1]}", rel, purpose)
        elif rel == "LICENSE":
            add("LICENSES/python-pptx.txt", rel, purpose)
        if private and parts[0] == "features":
            add(PRIVATE_COPY, rel, "private-lane font for text-fit parity", True)
    return assets


def font_assets(work: pathlib.Path) -> list[Asset]:
    assets: list[Asset] = []

    def add(dest, src, source, licence, purpose):
        assets.append(Asset(dest, src, source, licence, "public", purpose))

    carlito_purpose = "Calibri-metric-compatible text-fit font"
    for style, sha in CARLITO.items():
        name = f"Carlito-{style}.ttf"
        url = f"{GOOGLE_FONTS}/carlito/{name}"
        src = fetch(Download(name, url, sha))
        add(f"tests/corpus/fonts/{name}", src, url, OFL, carlito_purpose)
    url = f"{GOOGLE_FONTS}/carlito/OFL.txt"
    src = fetch(Download("Carlito OFL.txt", url, CARLITO_OFL))
    add("LICENSES/fonts/Carlito-OFL.txt", src, url, OFL, "Carlito licence text")

    for style, sha in NOTO_SANS.items():
        name = f"NotoSans-{style}.ttf"
        url = f"{NOTO}/{name}"
        src = fetch(Download(name, url, sha))
        add(f"tests/corpus/fonts/{name}", src, url, OFL, "wide-coverage text-fit font")
    url = f"{GOOGLE_FONTS}/notosans/OFL.txt"
    src = fetch(Download("NotoSans OFL.txt", url, NOTO_OFL))
    add("LICENSES/fonts/NotoSans-OFL.txt", src, url, OFL, "Noto Sans licence text")

    archive = fetch(Download("DejaVu tarball", DEJAVU_URL, DEJAVU_SHA256))
    members = [f"{DEJAVU_ROOT}/LICENSE"]
    members += [f"{DEJAVU_ROOT}/ttf/{name}.ttf" for name in DEJAVU_SANS]
    unpack(archive, work, members)
    for name, sha in DEJAVU_SANS.items():
        rel = f"{DEJAVU_ROOT}/ttf/{name}.ttf"
        src = work / rel
        if digest(src.read_bytes()) != sha:
            raise VendorError(f"{rel}: sha256 differs from the pinned value")
        add(
            f"tests/corpus/fonts/{name}.ttf",
            src,
            f"{DEJAVU_URL}:{rel}",
            DEJAVU_LICENCE,
            "metric-diverse text-fit font",
        )
    licence = work / DEJAVU_ROOT / "LICENSE"
    if digest(licence.read_bytes()) != DEJAVU_LICENCE_SHA256:
        raise VendorError("DejaVu LICENSE differs from the pinned value")
    add(
        "LICENSES/fonts/DejaVu-LICENSE.txt",
        licence,
        f"{DEJAVU_URL}:{DEJAVU_ROOT}/LICENSE",
        DEJAVU_LICENCE,
        "DejaVu licence text",
    )
    return assets


def real_deck_assets() -> list[Asset]:
    """The decks of the external corpus the tests need on every machine."""
    listed = {
        row["id"]: row for row in tomllib.loads(EXTERNAL.read_text("utf-8"))["file"]
    }
    assets: list[Asset] = []
    for deck, purpose in REAL_DECKS.items():
        row = listed[deck]
        src = fetch(Download(deck, row["url"], row["sha256"]))
        dest = f"tests/corpus/vendored/{pathlib.PurePosixPath(deck).name}"
        assets.append(Asset(dest, src, row["url"], row["license"], "public", purpose))
    return assets


def manifest_text(assets: list[Asset], hashes: dict[str, str]) -> str:
    lines = ["# Generated by scripts/vendor_upstream.py; do not edit by hand.\n"]
    for asset in sorted(assets, key=lambda a: a.path):
        lines.append("\n[[file]]\n")
        for key, value in (
            ("path", asset.path),
            ("sha256", hashes[asset.path]),
            ("source", asset.source),
            ("licence", asset.licence),
            ("redistribution", asset.redistribution),
            ("purpose", asset.purpose),
        ):
            lines.append(f"{key} = {json.dumps(value)}\n")
    return "".join(lines)


def plan(work: pathlib.Path) -> list[Asset]:
    sdist = fetch(Download("python-pptx sdist", SDIST_URL, SDIST_SHA256))
    tree = work / "sdist"
    unpack(sdist, tree)
    assets = sdist_assets(tree) + font_assets(work / "fonts") + real_deck_assets()
    seen: dict[str, str] = {}
    for asset in assets:
        folded = asset.path.casefold()
        if folded in seen:
            raise VendorError(f"{asset.path} collides with {seen[folded]}")
        seen[folded] = asset.path
    return assets


def vendor(root: pathlib.Path, force: bool) -> str:
    with tempfile.TemporaryDirectory(prefix="vendor-") as scratch:
        assets = plan(pathlib.Path(scratch))
        hashes = {a.path: digest(a.src.read_bytes()) for a in assets}

        missing, conflicts = [], []
        for asset in assets:
            target = root / asset.path
            if not target.is_file():
                missing.append(asset)
            elif digest(target.read_bytes()) != hashes[asset.path]:
                conflicts.append(asset)
        if conflicts and not force:
            names = "\n".join(f"  {a.path}" for a in conflicts)
            raise VendorError(
                f"{len(conflicts)} vendored file(s) differ from the pinned "
                f"upstream copy; rerun with --force to overwrite:\n{names}"
            )

        for asset in missing + conflicts:
            target = root / asset.path
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(asset.src, target)

        manifest = root / MANIFEST
        text = manifest_text(assets, hashes)
        stale = not manifest.is_file() or manifest.read_text("utf-8") != text
        if stale:
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(text, "utf-8")

    written = len(missing) + len(conflicts)
    if not written and not stale:
        return "up to date"
    return f"vendored {written} file(s); manifest {'updated' if stale else 'current'}"


def verify(root: pathlib.Path) -> list[str]:
    """Compare every manifest row with the file on disk; no network, nothing written."""
    manifest = root / MANIFEST
    if not manifest.is_file():
        return [f"{MANIFEST} is missing"]
    rows = tomllib.loads(manifest.read_text("utf-8"))["file"]
    problems = []
    for row in rows:
        target = root / row["path"]
        if not target.is_file():
            if row["redistribution"] != "private-lane":
                problems.append(f"missing: {row['path']}")
        elif digest(target.read_bytes()) != row["sha256"]:
            problems.append(f"modified: {row['path']}")
    return problems


def up_to_date(root: pathlib.Path) -> bool:
    """True when the manifest exists and every file it lists is present with its hash."""
    manifest = root / MANIFEST
    if not manifest.is_file():
        return False
    rows = tomllib.loads(manifest.read_text("utf-8")).get("file", [])
    return bool(rows) and all(
        (root / row["path"]).is_file()
        and digest((root / row["path"]).read_bytes()) == row["sha256"]
        for row in rows
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check vendored files against the manifest hashes (offline) and exit",
    )
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
    )
    parser.add_argument(
        "--refetch",
        action="store_true",
        help="download and compare even when every manifest file is present and verified",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite vendored files that differ from the pinned copy",
    )
    args = parser.parse_args(argv)
    if args.verify:
        problems = verify(args.root)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            print(f"{len(problems)} pristine fixture problem(s)", file=sys.stderr)
            return 1
        print("pristine fixtures match the manifest")
        return 0
    if not (args.refetch or args.force) and up_to_date(args.root):
        print("up to date")
        return 0
    try:
        print(vendor(args.root, args.force))
    except VendorError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
