"""Loader, schema, OPC package, and Git integrity checks for the T34 real-deck corpus."""

from __future__ import annotations

import datetime
import hashlib
import os
import pathlib
import posixpath
import re
import subprocess
import zipfile
from dataclasses import dataclass

from lxml import etree as ET

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
REAL_CORPUS_DIR = REPO / "tests" / "corpus" / "real"
MANIFEST_PATH = REAL_CORPUS_DIR / "manifest.toml"
EXPORT_RECORDS_PATH = REAL_CORPUS_DIR / "export-records.toml"
PRIVATE_ENV = "RUSTY_PPTX_PRIVATE_CORPUS"

REQUIRED_PRODUCERS = ("powerpoint", "google-slides", "keynote", "libreoffice")
REQUIRED_TRAITS = ("macro", "media", "charts", "extensions")
MIN_DECK_COUNT = 20

SYNTHETIC_LICENSE = "MIT"
SYNTHETIC_SOURCE = "authored for rusty-pptx tests, MIT"
APPROVED_PUBLIC_LICENSES = frozenset(
    {
        "MIT",
        "Apache-2.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "CC0-1.0",
        "CC-BY-4.0",
        "CC-BY-SA-4.0",
    }
)

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
_REGULAR_GIT_MODES = frozenset({"100644", "100755"})

_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_EP_NS = "http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"

_OFFICE_DOC_REL = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument"
)
_EXT_PROPS_REL = (
    "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
    "extended-properties"
)
_SLIDE_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide"
_CHART_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart"
_MEDIA_RELS = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/audio",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/video",
        "http://schemas.microsoft.com/office/2007/relationships/media",
    }
)
_MACRO_MAIN_CT = "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml"
_CHART_CT = "application/vnd.openxmlformats-officedocument.drawingml.chart+xml"


@dataclass(frozen=True)
class DeckEntry:
    id: str
    file: str
    sha256: str
    producer: str
    producer_version: str
    authored: str
    traits: tuple[str, ...]
    redistribution: str
    license: str
    source: str
    expected_pages: int

    def resolve_path(self, *, root: pathlib.Path = REAL_CORPUS_DIR) -> pathlib.Path:
        if self.redistribution == "public":
            return (root / self.file).resolve()
        private_root = os.environ.get(PRIVATE_ENV)
        if not private_root:
            raise LookupError(
                f"{PRIVATE_ENV} is not set; cannot resolve private deck {self.id!r}"
            )
        name = self.file.removeprefix("private:")
        return (pathlib.Path(private_root) / "real" / name).resolve()


@dataclass(frozen=True)
class ExportRecord:
    sha256: str
    producer: str
    producer_version: str
    method: str
    verified_at: str
    license: str
    source: str
    redistribution_evidence: str


@dataclass(frozen=True)
class RealCorpusManifest:
    decks: tuple[DeckEntry, ...]
    missing: dict[str, str]


@dataclass(frozen=True)
class GitIndexEntry:
    mode: str
    oid: str
    stage: int
    path: str


@dataclass(frozen=True)
class PackageInspection:
    presentation_part: str
    presentation_content_type: str
    active_slides: tuple[str, ...]
    reachable_parts: frozenset[str]
    has_reachable_media: bool
    has_reachable_chart: bool
    has_reachable_extension: bool
    has_reachable_hyperlink: bool
    application: str | None
    app_version: str | None


def sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _require_nonempty_str(raw: dict, key: str, ctx: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{ctx}: {key!r} must be a non-empty string")
    return value


def _require_iso_date(raw: dict, key: str, ctx: str) -> str:
    value = _require_nonempty_str(raw, key, ctx)
    try:
        datetime.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{ctx}: {key} must be YYYY-MM-DD: {value!r}") from exc
    return value


def _canonical_file_key(file_ref: str, redistribution: str) -> str:
    if redistribution == "public":
        return posixpath.normpath(file_ref).casefold()
    return file_ref.casefold()


def parse_deck(raw: dict, index: int) -> DeckEntry:
    ctx = f"deck[{index}]"
    deck_id = _require_nonempty_str(raw, "id", ctx)
    ctx = f"deck[{index}] ({deck_id})"
    file_ref = _require_nonempty_str(raw, "file", ctx)
    sha256 = _require_nonempty_str(raw, "sha256", ctx)
    if not _HEX64.match(sha256):
        raise ValueError(f"{ctx}: sha256 must be 64 lowercase hex chars")
    producer = _require_nonempty_str(raw, "producer", ctx)
    if producer not in REQUIRED_PRODUCERS:
        raise ValueError(f"{ctx}: unknown producer {producer!r}")
    producer_version = _require_nonempty_str(raw, "producer_version", ctx)
    authored = _require_iso_date(raw, "authored", ctx)

    traits_raw = raw.get("traits")
    if (
        not isinstance(traits_raw, list)
        or not traits_raw
        or not all(isinstance(t, str) and t.strip() for t in traits_raw)
    ):
        raise ValueError(f"{ctx}: traits must be a non-empty list of strings")
    if len(set(traits_raw)) != len(traits_raw):
        raise ValueError(f"{ctx}: duplicate entries in traits")

    redistribution = _require_nonempty_str(raw, "redistribution", ctx)
    if redistribution not in ("public", "private"):
        raise ValueError(
            f"{ctx}: redistribution must be 'public' or 'private', got {redistribution!r}"
        )
    if redistribution == "public":
        rel = pathlib.PurePosixPath(file_ref)
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or len(rel.parts) < 2
            or rel.parts[0] != "public"
            or rel.suffix not in (".pptx", ".pptm")
            or posixpath.normpath(file_ref) != file_ref
        ):
            raise ValueError(
                f"{ctx}: public file must be a canonical path under 'public/' "
                "with .pptx/.pptm suffix"
            )
    else:
        if not file_ref.startswith("private:"):
            raise ValueError(f"{ctx}: private file must start with 'private:'")
        name = file_ref.removeprefix("private:")
        if not _SAFE_NAME.match(name) or not name.endswith((".pptx", ".pptm")):
            raise ValueError(
                f"{ctx}: private filename must be a plain .pptx/.pptm name"
            )

    license_str = _require_nonempty_str(raw, "license", ctx)
    source = _require_nonempty_str(raw, "source", ctx)
    if redistribution == "public":
        if license_str not in APPROVED_PUBLIC_LICENSES:
            raise ValueError(
                f"{ctx}: public fixture has unapproved license {license_str!r}; "
                f"must be one of {sorted(APPROVED_PUBLIC_LICENSES)}"
            )
        if source == SYNTHETIC_SOURCE and license_str != SYNTHETIC_LICENSE:
            raise ValueError(
                f"{ctx}: synthetic fixture must declare license {SYNTHETIC_LICENSE!r}"
            )
        if "authored for rusty-pptx" in source and (
            source != SYNTHETIC_SOURCE or license_str != SYNTHETIC_LICENSE
        ):
            raise ValueError(
                f"{ctx}: synthetic fixture must use exact license/source "
                f"({SYNTHETIC_LICENSE!r}, {SYNTHETIC_SOURCE!r})"
            )

    expected_pages = raw.get("expected_pages")
    if (
        isinstance(expected_pages, bool)
        or not isinstance(expected_pages, int)
        or expected_pages < 1
    ):
        raise ValueError(f"{ctx}: expected_pages must be a positive integer")

    return DeckEntry(
        id=deck_id,
        file=file_ref,
        sha256=sha256,
        producer=producer,
        producer_version=producer_version,
        authored=authored,
        traits=tuple(traits_raw),
        redistribution=redistribution,
        license=license_str,
        source=source,
        expected_pages=expected_pages,
    )


def parse_manifest_text(text: str) -> RealCorpusManifest:
    data = tomllib.loads(text)

    raw_decks = data.get("deck", [])
    if not isinstance(raw_decks, list):
        raise TypeError("manifest 'deck' must be an array of tables")
    decks = tuple(parse_deck(row, i) for i, row in enumerate(raw_decks))

    ids = [d.id for d in decks]
    if len(set(ids)) != len(ids):
        dups = sorted({x for x in ids if ids.count(x) > 1})
        raise ValueError(f"duplicate deck ids: {dups}")

    seen_files: dict[str, str] = {}
    seen_shas: dict[str, str] = {}
    for deck in decks:
        fkey = _canonical_file_key(deck.file, deck.redistribution)
        if fkey in seen_files:
            raise ValueError(
                f"duplicate canonical file reference {deck.file!r} "
                f"(decks {seen_files[fkey]!r} and {deck.id!r})"
            )
        seen_files[fkey] = deck.id
        if deck.sha256 in seen_shas:
            raise ValueError(
                f"duplicate sha256 {deck.sha256} "
                f"(decks {seen_shas[deck.sha256]!r} and {deck.id!r})"
            )
        seen_shas[deck.sha256] = deck.id

    raw_missing = data.get("missing", {})
    if not isinstance(raw_missing, dict):
        raise TypeError("manifest '[missing]' must be a table")
    missing: dict[str, str] = {}
    for producer, reason in raw_missing.items():
        if producer not in REQUIRED_PRODUCERS:
            raise ValueError(f"[missing]: unknown producer {producer!r}")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"[missing].{producer}: reason must be a non-empty string")
        missing[producer] = reason

    return RealCorpusManifest(decks=decks, missing=missing)


def load_manifest(path: pathlib.Path = MANIFEST_PATH) -> RealCorpusManifest:
    if not path.is_file():
        raise FileNotFoundError(f"real-deck corpus manifest not found: {path}")
    return parse_manifest_text(path.read_text("utf-8"))


def parse_export_records_text(text: str) -> dict[str, ExportRecord]:
    data = tomllib.loads(text)
    raw_records = data.get("record", [])
    if not isinstance(raw_records, list):
        raise TypeError("export-records 'record' must be an array of tables")
    records: dict[str, ExportRecord] = {}
    for idx, raw in enumerate(raw_records):
        ctx = f"record[{idx}]"
        sha256 = _require_nonempty_str(raw, "sha256", ctx)
        if not _HEX64.match(sha256):
            raise ValueError(f"{ctx}: sha256 must be 64 lowercase hex chars")
        if sha256 in records:
            raise ValueError(f"{ctx}: duplicate export record for sha256 {sha256}")
        producer = _require_nonempty_str(raw, "producer", ctx)
        if producer not in REQUIRED_PRODUCERS:
            raise ValueError(f"{ctx}: unknown producer {producer!r}")
        records[sha256] = ExportRecord(
            sha256=sha256,
            producer=producer,
            producer_version=_require_nonempty_str(raw, "producer_version", ctx),
            method=_require_nonempty_str(raw, "method", ctx),
            verified_at=_require_iso_date(raw, "verified_at", ctx),
            license=_require_nonempty_str(raw, "license", ctx),
            source=_require_nonempty_str(raw, "source", ctx),
            redistribution_evidence=_require_nonempty_str(
                raw, "redistribution_evidence", ctx
            ),
        )
    return records


def load_export_records(
    path: pathlib.Path = EXPORT_RECORDS_PATH,
) -> dict[str, ExportRecord]:
    if not path.is_file():
        raise FileNotFoundError(f"export-records ledger not found: {path}")
    return parse_export_records_text(path.read_text("utf-8"))


def verify_export_record(
    deck: DeckEntry,
    records: dict[str, ExportRecord],
    *,
    repo: pathlib.Path = REPO,
) -> list[str]:
    problems: list[str] = []
    rec = records.get(deck.sha256)
    if rec is None:
        return [f"{deck.id}: missing reviewed export record for sha256 {deck.sha256}"]
    if rec.producer != deck.producer:
        problems.append(
            f"{deck.id}: producer {deck.producer!r} does not match export record "
            f"{rec.producer!r} for sha256 {deck.sha256}"
        )
    if rec.producer_version != deck.producer_version:
        problems.append(
            f"{deck.id}: producer_version {deck.producer_version!r} does not match "
            f"export record {rec.producer_version!r}"
        )
    if rec.license != deck.license or rec.source != deck.source:
        problems.append(
            f"{deck.id}: license/source mismatch against export record for {deck.sha256}"
        )
    if deck.redistribution == "public":
        if deck.source == SYNTHETIC_SOURCE:
            if (
                rec.license != SYNTHETIC_LICENSE
                or rec.redistribution_evidence != SYNTHETIC_SOURCE
            ):
                problems.append(
                    f"{deck.id}: synthetic public fixture export record must confirm "
                    f"{SYNTHETIC_SOURCE!r}"
                )
        else:
            ev_path = (repo / rec.redistribution_evidence).resolve()
            licenses_dir = (repo / "LICENSES").resolve()
            if not ev_path.is_relative_to(licenses_dir) or not ev_path.is_file():
                problems.append(
                    f"{deck.id}: third-party public fixture must point "
                    f"redistribution_evidence to an existing file under LICENSES/, "
                    f"got {rec.redistribution_evidence!r}"
                )
    return problems


def _rels_part_for(part: str) -> str:
    if not part:
        return "_rels/.rels"
    directory, filename = posixpath.split(part)
    return posixpath.join(directory, "_rels", f"{filename}.rels")


def _resolve_rel_target(source_part: str, target: str) -> str:
    if target.startswith("/"):
        return posixpath.normpath(target.lstrip("/"))
    return posixpath.normpath(posixpath.join(posixpath.dirname(source_part), target))


def _parse_rels(
    zf: zipfile.ZipFile, names: set[str], part: str
) -> dict[str, tuple[str, str]]:
    rp = _rels_part_for(part)
    if rp not in names:
        return {}
    root = ET.fromstring(zf.read(rp))
    rels: dict[str, tuple[str, str]] = {}
    for rel in root.findall(f"{{{_REL_NS}}}Relationship"):
        if rel.get("TargetMode") == "External":
            continue
        rid = rel.get("Id")
        rtype = rel.get("Type")
        target = rel.get("Target")
        if rid and rtype and target:
            rels[rid] = (rtype, _resolve_rel_target(part, target))
    return rels


def inspect_ooxml_package(path: pathlib.Path) -> PackageInspection:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        if "[Content_Types].xml" not in names:
            raise ValueError(f"{path.name}: missing [Content_Types].xml")

        ct_root = ET.fromstring(zf.read("[Content_Types].xml"))
        overrides = {
            (el.get("PartName") or "").lstrip("/").lower(): el.get("ContentType") or ""
            for el in ct_root.findall(f"{{{_CT_NS}}}Override")
        }
        defaults = {
            (el.get("Extension") or "").lower(): el.get("ContentType") or ""
            for el in ct_root.findall(f"{{{_CT_NS}}}Default")
        }

        def content_type_of(part: str) -> str:
            low = part.lower()
            if low in overrides:
                return overrides[low]
            ext = posixpath.splitext(part)[1].lstrip(".").lower()
            return defaults.get(ext, "")

        root_rels = _parse_rels(zf, names, "")
        pres_targets = [
            tgt for typ, tgt in root_rels.values() if typ == _OFFICE_DOC_REL
        ]
        if len(pres_targets) != 1 or pres_targets[0] not in names:
            raise ValueError(
                f"{path.name}: could not resolve unique officeDocument presentation part"
            )
        pres_part = pres_targets[0]
        pres_ct = content_type_of(pres_part)

        pres_rels = _parse_rels(zf, names, pres_part)
        pres_xml = ET.fromstring(zf.read(pres_part))
        active_slides: list[str] = []
        for sld_id in pres_xml.findall(f".//{{{_P_NS}}}sldIdLst/{{{_P_NS}}}sldId"):
            rid = sld_id.get(f"{{{_R_NS}}}id")
            if not rid or rid not in pres_rels:
                raise ValueError(
                    f"{path.name}: presentation sldId references missing rId {rid!r}"
                )
            rtype, target = pres_rels[rid]
            if rtype != _SLIDE_REL or target not in names:
                raise ValueError(
                    f"{path.name}: sldId {rid!r} resolves to invalid slide target {target!r}"
                )
            active_slides.append(target)

        # Walk reachable internal parts starting from the presentation part,
        # following only active slide relationships on the presentation part.
        active_slide_set = set(active_slides)
        visited: set[str] = {pres_part}
        queue: list[str] = [pres_part]
        edges: list[tuple[str, str, str]] = []
        while queue:
            cur = queue.pop(0)
            for rtype, target in _parse_rels(zf, names, cur).values():
                if (
                    cur == pres_part
                    and rtype == _SLIDE_REL
                    and target not in active_slide_set
                ):
                    continue
                if target in names:
                    edges.append((cur, rtype, target))
                    if target not in visited:
                        visited.add(target)
                        queue.append(target)

        has_media = any(rtype in _MEDIA_RELS for _, rtype, _ in edges)

        has_chart = False
        for _, rtype, target in edges:
            if rtype == _CHART_REL and content_type_of(target) == _CHART_CT:
                chart_root = ET.fromstring(zf.read(target))
                if chart_root.tag == f"{{{_C_NS}}}chartSpace":
                    has_chart = True
                    break

        has_ext = False
        for part in visited:
            ct = content_type_of(part)
            if (
                ct.endswith("+xml")
                or ct in ("application/xml", "text/xml")
                or part.endswith(".xml")
            ):
                doc = ET.fromstring(zf.read(part))
                for el in doc.iter():
                    if (
                        isinstance(el.tag, str)
                        and ET.QName(el).localname == "extLst"
                        and any(
                            isinstance(ch.tag, str) and ET.QName(ch).localname == "ext"
                            for ch in el
                        )
                    ):
                        has_ext = True
                        break
            if has_ext:
                break

        has_link = False
        for part in visited:
            if part.startswith("ppt/slides/") and part.endswith(".xml"):
                doc = ET.fromstring(zf.read(part))
                if any(
                    isinstance(el.tag, str)
                    and ET.QName(el).localname in ("hlinkClick", "hlinkHover")
                    for el in doc.iter()
                ):
                    has_link = True
                    break

        application: str | None = None
        app_version: str | None = None
        ext_prop_targets = [
            tgt
            for typ, tgt in root_rels.values()
            if typ == _EXT_PROPS_REL and tgt in names
        ]
        if ext_prop_targets:
            app_root = ET.fromstring(zf.read(ext_prop_targets[0]))
            application = app_root.findtext(f"{{{_EP_NS}}}Application")
            app_version = app_root.findtext(f"{{{_EP_NS}}}AppVersion")

        return PackageInspection(
            presentation_part=pres_part,
            presentation_content_type=pres_ct,
            active_slides=tuple(active_slides),
            reachable_parts=frozenset(visited),
            has_reachable_media=has_media,
            has_reachable_chart=has_chart,
            has_reachable_extension=has_ext,
            has_reachable_hyperlink=has_link,
            application=application,
            app_version=app_version,
        )


def verify_producer_markers(deck: DeckEntry, info: PackageInspection) -> list[str]:
    problems: list[str] = []
    app = info.application or ""
    ver = info.app_version or ""
    if deck.producer == "libreoffice":
        expected_prefix = f"LibreOffice/{deck.producer_version}"
        if not app.startswith(expected_prefix):
            problems.append(
                f"{deck.id}: libreoffice deck app.xml Application {app!r} does not "
                f"start with {expected_prefix!r}"
            )
    elif deck.producer == "powerpoint":
        if "Microsoft" not in app or "PowerPoint" not in app or "LibreOffice" in app:
            problems.append(
                f"{deck.id}: powerpoint deck app.xml Application {app!r} is not "
                "Microsoft PowerPoint"
            )
        declared_major = deck.producer_version.split(".", 1)[0]
        if ver and not ver.startswith(f"{declared_major}."):
            problems.append(
                f"{deck.id}: powerpoint deck AppVersion {ver!r} conflicts with "
                f"declared producer_version {deck.producer_version!r}"
            )
    elif deck.producer in ("keynote", "google-slides") and (
        "LibreOffice" in app or ("Microsoft" in app and "PowerPoint" in app)
    ):
        problems.append(
            f"{deck.id}: {deck.producer} deck carries conflicting exporter marker "
            f"Application={app!r}"
        )
    return problems


def verify_public_deck_package(
    deck: DeckEntry,
    path: pathlib.Path,
    records: dict[str, ExportRecord] | None = None,
    *,
    repo: pathlib.Path = REPO,
) -> list[str]:
    problems: list[str] = []
    info = inspect_ooxml_package(path)
    problems.extend(verify_producer_markers(deck, info))
    if records is not None:
        problems.extend(verify_export_record(deck, records, repo=repo))

    if len(info.active_slides) != deck.expected_pages:
        problems.append(
            f"{deck.id}: expected_pages={deck.expected_pages} but presentation "
            f"references {len(info.active_slides)} active slide(s)"
        )
    if "macro" in deck.traits:
        if path.suffix != ".pptm":
            problems.append(f"{deck.id}: macro deck must have .pptm suffix")
        if info.presentation_content_type != _MACRO_MAIN_CT:
            problems.append(
                f"{deck.id}: macro deck presentation content type is "
                f"{info.presentation_content_type!r}, expected {_MACRO_MAIN_CT!r}"
            )
    if "media" in deck.traits and not info.has_reachable_media:
        problems.append(f"{deck.id}: media deck has no reachable media part")
    if "charts" in deck.traits and not info.has_reachable_chart:
        problems.append(f"{deck.id}: charts deck has no reachable chartSpace part")
    if "extensions" in deck.traits and not info.has_reachable_extension:
        problems.append(
            f"{deck.id}: extensions deck has no reachable extLst/ext XML element"
        )
    if "hyperlinks" in deck.traits and not info.has_reachable_hyperlink:
        problems.append(
            f"{deck.id}: hyperlinks deck has no hlinkClick or hlinkHover on a slide"
        )
    return problems


def git_index_entries(repo: pathlib.Path = REPO) -> list[GitIndexEntry]:
    raw = subprocess.run(
        ["git", "ls-files", "-s", "-z"],
        cwd=repo,
        capture_output=True,
        check=True,
    ).stdout
    entries: list[GitIndexEntry] = []
    for rec in raw.split(b"\x00"):
        if not rec:
            continue
        meta_b, path_b = rec.split(b"\t", 1)
        mode, oid, stage_s = meta_b.decode("ascii").split(" ")
        entries.append(
            GitIndexEntry(
                mode=mode,
                oid=oid,
                stage=int(stage_s),
                path=path_b.decode("utf-8", "surrogateescape"),
            )
        )
    return entries


def git_cat_blobs(repo: pathlib.Path, oids: list[str]) -> dict[str, bytes]:
    if not oids:
        return {}
    unique = list(dict.fromkeys(oids))
    proc = subprocess.Popen(
        ["git", "cat-file", "--batch"],
        cwd=repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    assert proc.stdin is not None and proc.stdout is not None
    payload = ("\n".join(unique) + "\n").encode("ascii")
    proc.stdin.write(payload)
    proc.stdin.close()
    result: dict[str, bytes] = {}
    for oid in unique:
        header = proc.stdout.readline().decode("ascii").strip().split(" ")
        if len(header) != 3 or header[1] != "blob":
            raise RuntimeError(f"git cat-file failed for {oid}: {header}")
        size = int(header[2])
        data = proc.stdout.read(size)
        proc.stdout.read(1)  # trailing LF
        result[oid] = data
    if proc.wait() != 0:
        raise RuntimeError(f"git cat-file exited with {proc.returncode}")
    return result


def check_git_privacy(
    manifest: RealCorpusManifest,
    *,
    repo: pathlib.Path = REPO,
) -> list[str]:
    entries = git_index_entries(repo)
    problems: list[str] = []

    allowed_real = {
        "tests/corpus/real/manifest.toml",
        "tests/corpus/real/export-records.toml",
        *(
            f"tests/corpus/real/{d.file}"
            for d in manifest.decks
            if d.redistribution == "public"
        ),
    }
    private_names = {
        d.file.removeprefix("private:")
        for d in manifest.decks
        if d.redistribution == "private"
    }
    private_shas = {
        d.sha256: d.id for d in manifest.decks if d.redistribution == "private"
    }

    for entry in entries:
        p = entry.path
        parts = pathlib.PurePosixPath(p).parts
        if p.startswith("tests/private/") or p == "tests/private":
            problems.append(f"tracked file in private fixture directory: {p}")
        if p.startswith("tests/corpus/real/") and p not in allowed_real:
            problems.append(f"unlisted tracked file inside tests/corpus/real/: {p}")
        if parts and parts[-1] in private_names:
            problems.append(f"registered private deck filename tracked by git: {p}")

    if private_shas:
        regular_entries = [
            e for e in entries if e.stage == 0 and e.mode in _REGULAR_GIT_MODES
        ]
        blobs = git_cat_blobs(repo, [e.oid for e in regular_entries])
        for entry in regular_entries:
            digest = hashlib.sha256(blobs[entry.oid]).hexdigest()
            if digest in private_shas:
                problems.append(
                    f"tracked blob {entry.path!r} matches registered private deck "
                    f"{private_shas[digest]!r} (sha256 {digest})"
                )

    return problems


def check_git_snapshot_integrity(
    *,
    repo: pathlib.Path = REPO,
    real_dir: pathlib.Path = REAL_CORPUS_DIR,
    manifest_path: pathlib.Path = MANIFEST_PATH,
    records_path: pathlib.Path | None = None,
) -> list[str]:
    problems: list[str] = []
    wt_manifest = load_manifest(manifest_path)

    # 1. Working-tree check (regular files, exact sha256, no orphans on disk).
    public_dir = (real_dir / "public").resolve()
    declared_wt: set[pathlib.Path] = set()
    for deck in wt_manifest.decks:
        if deck.redistribution != "public":
            continue
        path = deck.resolve_path(root=real_dir)
        if not path.is_relative_to(public_dir):
            problems.append(f"{deck.id}: {path} escapes {public_dir}")
            continue
        if path.is_symlink() or not path.is_file():
            problems.append(
                f"{deck.id}: missing or non-regular public deck {deck.file}"
            )
            continue
        actual = sha256_file(path)
        if actual != deck.sha256:
            problems.append(
                f"{deck.id}: disk sha256 mismatch (manifest {deck.sha256}, disk {actual})"
            )
        declared_wt.add(path)

    on_disk = (
        {p.resolve() for p in public_dir.rglob("*") if p.is_file() or p.is_symlink()}
        if public_dir.is_dir()
        else set()
    )
    for orphan in sorted(on_disk - declared_wt):
        problems.append(
            f"unlisted file on disk in tests/corpus/real/public: "
            f"{orphan.relative_to(real_dir).as_posix()}"
        )

    # 2. Git-index snapshot check: read manifest & every public deck from the index.
    entries = git_index_entries(repo)
    by_path: dict[str, list[GitIndexEntry]] = {}
    for entry in entries:
        by_path.setdefault(entry.path, []).append(entry)

    manifest_rel = manifest_path.resolve().relative_to(repo.resolve()).as_posix()
    manifest_entries = by_path.get(manifest_rel, [])
    if (
        len(manifest_entries) != 1
        or manifest_entries[0].stage != 0
        or manifest_entries[0].mode not in _REGULAR_GIT_MODES
    ):
        problems.append(
            f"manifest {manifest_rel} is not a clean regular tracked blob in Git index"
        )
        return problems

    oids_to_read = [manifest_entries[0].oid]
    for deck in wt_manifest.decks:
        if deck.redistribution != "public":
            continue
        deck_rel = (
            (real_dir / deck.file).resolve().relative_to(repo.resolve()).as_posix()
        )
        d_entries = by_path.get(deck_rel, [])
        if (
            len(d_entries) == 1
            and d_entries[0].stage == 0
            and d_entries[0].mode in _REGULAR_GIT_MODES
        ):
            oids_to_read.append(d_entries[0].oid)

    blobs = git_cat_blobs(repo, oids_to_read)
    index_manifest = parse_manifest_text(blobs[manifest_entries[0].oid].decode("utf-8"))

    # Fetch any blobs referenced by the index manifest that weren't in wt_manifest.
    extra_oids: list[str] = []
    for deck in index_manifest.decks:
        if deck.redistribution != "public":
            continue
        deck_rel = (
            (real_dir / deck.file).resolve().relative_to(repo.resolve()).as_posix()
        )
        d_entries = by_path.get(deck_rel, [])
        if (
            len(d_entries) == 1
            and d_entries[0].stage == 0
            and d_entries[0].mode in _REGULAR_GIT_MODES
            and d_entries[0].oid not in blobs
        ):
            extra_oids.append(d_entries[0].oid)
    if extra_oids:
        blobs.update(git_cat_blobs(repo, extra_oids))

    def _verify_index_decks(manifest_obj: RealCorpusManifest, label: str) -> set[str]:
        expected_rels: set[str] = set()
        for deck in manifest_obj.decks:
            if deck.redistribution != "public":
                continue
            deck_rel = (
                (real_dir / deck.file).resolve().relative_to(repo.resolve()).as_posix()
            )
            expected_rels.add(deck_rel)
            d_entries = by_path.get(deck_rel, [])
            if (
                len(d_entries) != 1
                or d_entries[0].stage != 0
                or d_entries[0].mode not in _REGULAR_GIT_MODES
            ):
                problems.append(
                    f"{deck.id} ({label}): {deck_rel} is not a regular tracked blob "
                    "in the Git index"
                )
                continue
            blob_sha = hashlib.sha256(blobs[d_entries[0].oid]).hexdigest()
            if blob_sha != deck.sha256:
                problems.append(
                    f"{deck.id} ({label}): Git index blob sha256 {blob_sha} != "
                    f"declared {deck.sha256}"
                )
        return expected_rels

    _verify_index_decks(wt_manifest, "working-tree manifest")
    index_public_rels = _verify_index_decks(index_manifest, "index manifest")

    real_public_prefix = (real_dir / "public").resolve().relative_to(
        repo.resolve()
    ).as_posix() + "/"
    for tracked_path in sorted(by_path):
        if (
            tracked_path.startswith(real_public_prefix)
            and tracked_path not in index_public_rels
        ):
            problems.append(
                f"unlisted tracked blob in Git index under {real_public_prefix}: "
                f"{tracked_path}"
            )

    if records_path is not None:
        rec_rel = records_path.resolve().relative_to(repo.resolve()).as_posix()
        rec_entries = by_path.get(rec_rel, [])
        if (
            len(rec_entries) != 1
            or rec_entries[0].stage != 0
            or rec_entries[0].mode not in _REGULAR_GIT_MODES
        ):
            problems.append(
                f"export-records {rec_rel} is not a clean regular tracked blob in Git index"
            )
        else:
            rec_blob = git_cat_blobs(repo, [rec_entries[0].oid])[rec_entries[0].oid]
            index_records = parse_export_records_text(rec_blob.decode("utf-8"))
            for deck in index_manifest.decks:
                problems.extend(verify_export_record(deck, index_records, repo=repo))

    return problems
