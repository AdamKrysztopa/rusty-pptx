"""Screen one untrusted deck; each line on stdout is a JSON object: producer, traits, screen.

    python -I scripts/screen_external_deck.py <deck>

scripts/fetch_external_corpus.py runs it under tests/child_watch.py, which holds the memory
ceiling and the wall clock. `traits` come from the ZIP and its XML, never from python-pptx.
"""

from __future__ import annotations

import json
import posixpath
import re
import sys
import zipfile

from lxml import etree

CFB_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
UNCOMPRESSED_CAP = 2**30
RATIO_CAP = 200
LARGE_IMAGE = 10 * 2**20
MANY_SLIDES = 200

TRAITS = (
    "video",
    "audio",
    "linked_media",
    "ole_object",
    "embedded_package",
    "embedded_fonts",
    "smartart",
    "ink",
    "model_3d",
    "p15_p16_extensions",
    "zoom",
    "morph",
    "modern_comments",
    "sections",
    "custom_xml",
    "digital_signature",
    "macros",
    "strict_ooxml",
    "not_zip",
    "encrypted_cfb",
    "large_image",
    "over_200_slides",
)

VIDEO_SUFFIXES = [
    "mp4",
    "m4v",
    "mov",
    "avi",
    "wmv",
    "mpg",
    "mpeg",
    "asf",
    "webm",
    "mkv",
    "swf",
]
AUDIO_SUFFIXES = ["mp3", "wav", "wma", "m4a", "aif", "aiff", "au", "mid", "midi", "ogg"]
IMAGE_SUFFIXES = [
    "png",
    "jpg",
    "jpeg",
    "gif",
    "bmp",
    "tif",
    "tiff",
    "emf",
    "wmf",
    "svg",
    "webp",
    "wdp",
    "jxr",
]
PACKAGE_SUFFIXES = [
    "xlsx",
    "xlsm",
    "xlsb",
    "xls",
    "docx",
    "docm",
    "doc",
    "pptx",
    "pptm",
    "ppt",
    "sldx",
    "sldm",
]

MICROSOFT = "http://schemas.microsoft.com/office"
DRAWINGML = (
    "http://schemas.openxmlformats.org/drawingml/2006/main",
    "http://purl.oclc.org/ooxml/drawingml/main",
)
PRESENTATIONML = (
    "http://schemas.openxmlformats.org/presentationml/2006/main",
    "http://purl.oclc.org/ooxml/presentationml/main",
)
INKML = "http://www.w3.org/2003/InkML"
MODEL_3D = f"{MICROSOFT}/drawing/2017/model3d"
MORPH = f"{MICROSOFT}/powerpoint/2015/09/main"
LATER_PML = re.compile(re.escape(MICROSOFT) + r"/powerpoint/201[2-7]/")
ZOOM = re.compile(
    re.escape(MICROSOFT) + r"/powerpoint/2016/(slide|section|summary)zoom"
)


def emit(**values) -> None:
    print(json.dumps(values), flush=True)


def parser() -> etree.XMLParser:
    return etree.XMLParser(resolve_entities=False, no_network=True)


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def namespace(tag: str) -> str:
    return tag[1:].rsplit("}", 1)[0] if tag.startswith("{") else ""


def suffix(name: str) -> str:
    return posixpath.splitext(name)[1][1:].lower()


def read_xml(package: zipfile.ZipFile, name):
    return etree.fromstring(package.read(name), parser())


def producer(package: zipfile.ZipFile) -> str:
    try:
        root = read_xml(package, "docProps/app.xml")
    except Exception:  # noqa: BLE001 - an unreadable app.xml names no producer
        return "unknown"
    values = {local(e.tag): (e.text or "") for e in root if isinstance(e.tag, str)}
    application = values.get("Application", "").strip()
    if not application:
        return "unknown"
    return " ".join(f"{application} {values.get('AppVersion', '')}".split())[:200]


def inventory(package: zipfile.ZipFile):
    """The parts with their content types, the relationships, the element names, and how
    many XML parts could not be read."""
    infos = [i for i in package.infolist() if not i.is_dir()]
    unread = 0
    defaults, overrides = {}, {}
    try:
        for entry in read_xml(package, "[Content_Types].xml").iter(etree.Element):
            if local(entry.tag) == "Default":
                defaults[entry.get("Extension", "").lower()] = entry.get("ContentType")
            elif local(entry.tag) == "Override":
                overrides[entry.get("PartName", "").lower()] = entry.get("ContentType")
    except Exception:  # noqa: BLE001 - counted in unread_parts
        unread += 1
    parts, relations, elements = [], [], set()
    for info in infos:
        name = info.filename
        kind = overrides.get("/" + name.lower()) or defaults.get(suffix(name)) or ""
        parts.append((name, kind.lower(), info.file_size))
        if suffix(name) not in ("xml", "rels") and not kind.endswith("+xml"):
            continue
        try:
            with package.open(info) as stream:
                for _, element in etree.iterparse(
                    stream, events=("end",), resolve_entities=False, no_network=True
                ):
                    elements.add(element.tag)
                    if local(element.tag) == "Relationship":
                        relations.append(
                            (element.get("Type", ""), element.get("TargetMode", ""))
                        )
                    element.clear(keep_tail=True)
        except Exception:  # noqa: BLE001 - counted in unread_parts
            unread += 1
    return parts, relations, elements, unread


def traits(package: zipfile.ZipFile) -> tuple[list[str], int]:
    parts, relations, elements, unread = inventory(package)
    names = [name.lower() for name, _, _ in parts]
    kinds = [kind for _, kind, _ in parts]
    found = set()

    def embedded(ending: str) -> bool:
        return any(
            kind.endswith(ending) and mode != "External" for kind, mode in relations
        )

    def related(ending: str) -> bool:
        return any(kind.endswith(ending) for kind, _ in relations)

    def element(local_name: str, spaces: tuple[str, ...]) -> bool:
        return any(f"{{{space}}}{local_name}" in elements for space in spaces)

    media = [(kind, suffix(name)) for name, kind, _ in parts]
    if embedded("/video") or any(
        kind.startswith("video/") or ext in VIDEO_SUFFIXES for kind, ext in media
    ):
        found.add("video")
    if (
        embedded("/audio")
        or element("wavAudioFile", DRAWINGML)
        or element("snd", DRAWINGML + PRESENTATIONML)
        or any(
            kind.startswith("audio/") or ext in AUDIO_SUFFIXES for kind, ext in media
        )
    ):
        found.add("audio")
    if any(
        mode == "External" and kind.endswith(("/video", "/audio", "/media"))
        for kind, mode in relations
    ):
        found.add("linked_media")
    if related("/oleObject") or element("oleObj", PRESENTATIONML):
        found.add("ole_object")
    if embedded("/package") or any(
        "/embeddings/" in name and suffix(name) in PACKAGE_SUFFIXES for name in names
    ):
        found.add("embedded_package")
    if related("/font") or element("embeddedFont", PRESENTATIONML):
        found.add("embedded_fonts")
    if related("/diagramData") or any("drawingml.diagramdata" in k for k in kinds):
        found.add("smartart")
    if "application/inkml+xml" in kinds or any(
        namespace(tag) == INKML or local(tag) == "contentPart" for tag in elements
    ):
        found.add("ink")
    if (
        related("/model3d")
        or any(kind.startswith("model/") for kind in kinds)
        or any(namespace(tag) == MODEL_3D for tag in elements)
    ):
        found.add("model_3d")
    spaces = {namespace(tag) for tag in elements}
    if any(LATER_PML.match(space) for space in spaces):
        found.add("p15_p16_extensions")
    if any(ZOOM.match(space) for space in spaces):
        found.add("zoom")
    if element("morph", (MORPH,)):
        found.add("morph")
    if "application/vnd.ms-powerpoint.comments+xml" in kinds or related(
        "/2018/10/relationships/comments"
    ):
        found.add("modern_comments")
    if any(
        local(tag) == "sectionLst" and namespace(tag).startswith(f"{MICROSOFT}/")
        for tag in elements
    ):
        found.add("sections")
    if any(name.startswith("customxml/") for name in names):
        found.add("custom_xml")
    if any(name.startswith("_xmlsignatures/") for name in names) or any(
        "/digital-signature/" in kind for kind, _ in relations
    ):
        found.add("digital_signature")
    if "application/vnd.ms-office.vbaproject" in kinds or any(
        posixpath.basename(name) == "vbaproject.bin" for name in names
    ):
        found.add("macros")
    strict = "http://purl.oclc.org/ooxml/"
    if any(space.startswith(strict) for space in spaces) or any(
        kind.startswith(strict) for kind, _ in relations
    ):
        found.add("strict_ooxml")
    if any(
        size > LARGE_IMAGE
        and (kind.startswith("image/") or suffix(name) in IMAGE_SUFFIXES)
        for name, kind, size in parts
    ):
        found.add("large_image")
    if sum(k.endswith("presentationml.slide+xml") for k in kinds) > MANY_SLIDES:
        found.add("over_200_slides")
    return [trait for trait in TRAITS if trait in found], unread


def first_line(error: BaseException, path: str) -> str:
    lines = str(error).replace(path, "<file>").replace(sys.prefix, "<env>").splitlines()
    return re.sub(r"0x[0-9a-fA-F]{6,}", "0x?", lines[0] if lines else "")[:200]


def opened(path: str) -> dict:
    import pptx
    from pptx.shapes.group import GroupShape
    from pptx.shapes.picture import Picture

    if pptx.__version__ != "1.0.2":
        raise SystemExit(
            f"the screen is defined by python-pptx 1.0.2, not {pptx.__version__}"
        )
    try:
        prs = pptx.Presentation(path)
        found = {
            "result": "ok",
            "slides": 0,
            "shapes": 0,
            "charts": False,
            "tables": False,
            "pictures": False,
            "notes": False,
            "media": False,
        }
        for slide in prs.slides:
            found["slides"] += 1
            found["notes"] |= slide.has_notes_slide
            pending = list(slide.shapes)
            while pending:
                shape = pending.pop()
                found["shapes"] += 1
                found["charts"] |= bool(getattr(shape, "has_chart", False))
                found["tables"] |= bool(getattr(shape, "has_table", False))
                found["pictures"] |= isinstance(shape, Picture)
                if isinstance(shape, GroupShape):
                    pending.extend(shape.shapes)
        found["media"] = any(
            part.content_type.startswith(("video/", "audio/"))
            for part in prs.part.package.iter_parts()
        )
        return found
    except MemoryError:
        return {"result": "memory"}
    except Exception as error:  # noqa: BLE001 - any raise is the outcome
        return {
            "result": "python_pptx_error",
            "exception": type(error).__name__,
            "message": first_line(error, path),
        }


def main(argv: list[str]) -> None:
    [path] = argv
    with open(path, "rb") as stream:
        compound = stream.read(len(CFB_MAGIC)) == CFB_MAGIC
    package = None
    if not compound:
        try:
            package = zipfile.ZipFile(path)
        except zipfile.BadZipFile:
            pass
    if package is None:
        found = ["not_zip"]
        if compound:
            with open(path, "rb") as stream:
                if "EncryptedPackage".encode("utf-16-le") in stream.read():
                    found.append("encrypted_cfb")
        emit(producer="unknown", traits=found, screen={"result": "not_a_zip"})
        return
    with package:
        total = sum(i.file_size for i in package.infolist())
        packed = sum(i.compress_size for i in package.infolist())
        if total > UNCOMPRESSED_CAP or total > RATIO_CAP * max(packed, 1):
            emit(
                screen={
                    "result": "zip_bomb_guard",
                    "uncompressed": total,
                    "compressed": packed,
                }
            )
            return
        emit(producer=producer(package))
        found, unread = traits(package)
        emit(traits=found, **({"unread_parts": unread} if unread else {}))
    emit(screen=opened(path))


if __name__ == "__main__":
    main(sys.argv[1:])
