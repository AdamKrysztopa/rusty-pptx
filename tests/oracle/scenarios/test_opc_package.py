# ruff: noqa: B023
"""`pptx.opc.package` and `pptx.package`: parts, relationships, the factory and the package
object, with the constants classes and the factory registrations."""

import io
import tempfile
import zipfile

from tests.oracle.harness import scenario

CT_SLIDE = "application/vnd.openxmlformats-officedocument.presentationml.slide+xml"
CT_MASTER = (
    "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"
)
CT_JPEG = "image/jpeg"
RELS = (
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
)
DECK = "minimal.pptx"


def classes(m):
    return m.imp("opc.package")


def desc(part):
    return [str(part.partname), part.content_type]


def zip_names(path):
    with zipfile.ZipFile(path) as z:
        return z.namelist()


class TranslatedCleanupSink(io.BytesIO):
    writes = 0

    def write(self, data):
        self.writes += 1
        if self.writes == 1:
            raise OSError("initial write")
        if self.writes == 2:
            try:
                self.fail_cleanup()
            except OSError as err:
                raise ValueError("translated cleanup") from err
        return super().write(data)

    def fail_cleanup(self):
        raise OSError("cleanup write")


@scenario
def scn_opc_constants(m, out):
    constants = m.imp("opc.constants")
    for name in (
        "CONTENT_TYPE",
        "NAMESPACE",
        "RELATIONSHIP_TARGET_MODE",
        "RELATIONSHIP_TYPE",
    ):
        cls = getattr(constants, name)
        m.record(f"{name} __mro__", cls.__mro__)
        m.record(
            f"{name} values",
            {k: v for k, v in vars(cls).items() if not k.startswith("_")},
        )
    m.record("registered content types", sorted(m.root.content_type_to_part_class_map))
    m.record(
        "registered like the factory",
        sorted(classes(m).PartFactory.part_type_for)
        == sorted(m.root.content_type_to_part_class_map),
    )
    m.record("package module", m.imp("package").Package.__mro__[1:])


@scenario
def scn_part_value_object(m, out):
    pkg = classes(m)
    packuri = m.imp("opc.packuri")
    PackURI = packuri.PackURI
    cls = pkg.Part
    m.record("Part __mro__", cls.__mro__)
    m.record("XmlPart __mro__", pkg.XmlPart.__mro__)
    m.record("OpcPackage __mro__", pkg.OpcPackage.__mro__)
    m.record(
        "_Relationships __mro__",
        [
            n
            for i, n in enumerate(c.__name__ for c in pkg._Relationships.__mro__)
            if i == 0 or n != "_Relationships"
        ],
    )
    m.record("_Relationship __mro__", pkg._Relationship.__mro__)
    m.record("PartFactory __mro__", pkg.PartFactory.__mro__)
    m.record("Part(None..., b'blob').blob", cls(None, None, None, b"blob").blob)
    part = cls(None, None, None, b"old")
    part.blob = b"new"
    m.record("set blob", part.blob)
    m.record("no blob", cls(None, None, None).blob)
    m.record("empty blob", cls(None, None, None, b"").blob)
    m.record("content type", cls(None, "ct", None).content_type)
    package = object()
    m.record("package identity", cls(None, None, package).package is package)
    m.record("partname", str(cls(PackURI("/part/name"), None, None).partname))
    part = cls(PackURI("/old/part/name"), None, None)
    part.partname = PackURI("/new/part/name")
    m.record("set partname", str(part.partname))
    m.attempt("set partname str", setattr, part, "partname", "/x")
    m.attempt("set partname None", setattr, part, "partname", None)
    m.record("rels base", part.rels is part.rels)
    m.record("rels len", len(part.rels))
    m.record("rels xml", part.rels.xml)
    m.record("_rels is rels", part._rels is part.rels)
    m.record(
        "blob from file path",
        len(cls(None, None, None, None)._blob_from_file(m.fixture(DECK))),
    )
    m.record(
        "blob from stream",
        cls(None, None, None, None)._blob_from_file(io.BytesIO(b"012345")),
    )
    stream = io.BytesIO(b"abcdef")
    stream.read(3)
    m.record(
        "blob from used stream", cls(None, None, None, None)._blob_from_file(stream)
    )
    m.attempt(
        "blob from bad path",
        cls(None, None, None, None)._blob_from_file,
        "/no/such/file",
    )
    m.attempt("Part.__init__ short", cls, None)
    m.attempt("Part no attribute part", lambda: cls(None, None, None).part)
    m.attempt("Part drop_rel", lambda: cls(None, None, None).drop_rel("rId1"))
    m.attempt("loaded", lambda: desc(cls.load(PackURI("/a/b.bin"), "x/y", None, b"1")))
    m.record("XmlPart.part is self", None)


@scenario
def scn_xmlpart_part_is_self(m, out):
    pkg = classes(m)
    oxml = m.imp("oxml")
    packuri = m.imp("opc.packuri")
    part = pkg.XmlPart(None, None, None, None)
    m.record("part is self", part.part is part)
    element = oxml.parse_xml(f'<p:sld {RELS}><b r:id="rId1"/></p:sld>')
    xml_part = pkg.XmlPart(
        packuri.PackURI("/ppt/a.xml"), "application/xml", None, element
    )
    m.record("part is self with element", xml_part.part is xml_part)
    m.record("element identity", xml_part._element is element)
    m.record("blob", xml_part.blob)
    m.attempt("blob setter", setattr, xml_part, "blob", b"x")
    m.attempt(
        "blob setter subclass",
        lambda: setattr(
            type("Sub", (pkg.XmlPart,), {})(None, None, None, None), "blob", b"x"
        ),
    )
    element.append(oxml.parse_xml(f"<c {RELS}/>"))
    m.record("blob after edit", xml_part.blob)
    m.record(
        "loaded blob",
        pkg.XmlPart.load(packuri.PackURI("/x.xml"), "t", None, b"<a><b/></a>").blob,
    )
    m.attempt("load bad", pkg.XmlPart.load, packuri.PackURI("/x.xml"), "t", None, b"<a")
    m.attempt(
        "load unicode", pkg.XmlPart.load, packuri.PackURI("/x.xml"), "t", None, "<a/>"
    )
    p2 = pkg.XmlPart(None, None, None, oxml.parse_xml("<a/>"))
    p2._element = oxml.parse_xml("<z/>")
    m.record("element rebound", p2.blob)
    m.record("rel ref count", pkg.XmlPart._rel_ref_count(xml_part, "rId1"))
    m.record("rel ref count none", pkg.XmlPart._rel_ref_count(xml_part, "rId9"))

    package = pkg.OpcPackage("unused")
    holder = pkg.XmlPart(
        packuri.PackURI("/ppt/h.xml"),
        "application/xml",
        package,
        oxml.parse_xml(
            f'<p:sld {RELS}><b r:id="rId1"/><c r:id="rId1"/><d r:id="rId2"/></p:sld>'
        ),
    )
    one = pkg.Part(
        packuri.PackURI("/ppt/one.bin"), "application/octet-stream", package, b"1"
    )
    two = pkg.Part(
        packuri.PackURI("/ppt/two.bin"), "application/octet-stream", package, b"2"
    )
    m.record("relate one", holder.relate_to(one, "t:one"))
    m.record("relate two", holder.relate_to(two, "t:two"))
    m.record("relate again", holder.relate_to(one, "t:one"))
    m.record("relate to another part, same type", holder.relate_to(two, "t:one"))
    m.record(
        "relate external, same type",
        holder.relate_to("http://example.com/z", "t:one", is_external=True),
    )
    m.record(
        "relate external again",
        holder.relate_to("http://example.com/z", "t:one", is_external=True),
    )
    m.record(
        "relate external",
        holder.relate_to("http://example.com/x", "t:ext", is_external=True),
    )
    m.attempt("relate external missing flag", holder.relate_to, "http://x", "t:ext")
    m.record(
        "rels",
        [(k, r.reltype, r.is_external, r.target_ref) for k, r in holder.rels.items()],
    )
    holder.drop_rel("rId1")
    m.record("after drop rId1 (two refs)", sorted(holder.rels))
    holder.drop_rel("rId2")
    m.record("after drop rId2 (one ref)", sorted(holder.rels))
    m.attempt("drop missing", holder.drop_rel, "rId77")
    holder.drop_rel("rId3")
    m.record("after drop rId3 (no refs)", sorted(holder.rels))
    m.record(
        "related_part",
        holder.related_part("rId1") is one if "rId1" in holder.rels else None,
    )
    m.attempt(
        "part_related_by",
        lambda: (
            [holder.part_related_by("t:one") is one] if "rId1" in holder.rels else None
        ),
    )
    m.attempt("part_related_by missing", holder.part_related_by, "t:none")
    m.attempt("related_part missing", holder.related_part, "rId99")
    m.attempt("target_ref missing", holder.target_ref, "rId99")


@scenario
def scn_partname_mutation(m, out):
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    package = pkg.OpcPackage.open(m.fixture(DECK))
    parts = list(package.iter_parts())
    m.record("before", [str(p.partname) for p in parts])
    layout = next(p for p in parts if "slideLayout" in str(p.partname))
    master = next(p for p in parts if "slideMaster" in str(p.partname))
    rel = master.rels
    targets = [(k, r.target_partname, r.target_ref) for k, r in rel.items()]
    m.record("master rels before", [(k, str(n), ref) for k, n, ref in targets])
    layout.partname = PackURI("/ppt/slideLayouts/renamed7.xml")
    m.record("renamed", str(layout.partname))
    m.record(
        "target_partname is cached", [str(r.target_partname) for r in rel.values()]
    )
    m.record("target_ref is cached", [r.target_ref for r in rel.values()])
    m.record("fresh iter names", [str(p.partname) for p in package.iter_parts()])
    scratch = tempfile.mkdtemp()
    path = f"{scratch}/renamed.pptx"
    package.save(path)
    m.record("saved names", zip_names(path))
    reopened = pkg.OpcPackage.open(path)
    m.record("reopened", [str(p.partname) for p in reopened.iter_parts()])
    m.record(
        "reopened rels",
        sorted(
            (str(p.partname), k, r.reltype, r.target_ref)
            for p in reopened.iter_parts()
            for k, r in p.rels.items()
        ),
    )
    m.attempt("rename to str", setattr, layout, "partname", "/ppt/x.xml")
    m.record(
        "next partname",
        str(package.next_partname("/ppt/slideLayouts/slideLayout%d.xml")),
    )
    m.record(
        "next partname slides", str(package.next_partname("/ppt/slides/slide%d.xml"))
    )
    m.attempt("next partname bad", package.next_partname, "/ppt/slides/slide.xml")
    m.attempt("next partname two", package.next_partname, "/%d/%d")


@scenario
def scn_raw_vs_typed_blob(m, out):
    pkg = classes(m)
    package = pkg.OpcPackage.open(m.fixture(DECK))
    parts = {str(p.partname): p for p in package.iter_parts()}
    thumb = parts["/docProps/thumbnail.jpeg"]
    master = parts["/ppt/slideMasters/slideMaster1.xml"]
    core = parts["/docProps/core.xml"]
    m.record("raw blob type", type(thumb.blob))
    m.record("raw blob len", len(thumb.blob))
    thumb.blob = b"replaced"
    m.record("raw replaced", thumb.blob)
    m.record("typed blob head", master.blob[:60])
    m.record("typed blob len", len(master.blob))
    m.record("typed blob stable", master.blob == master.blob)
    m.record(
        "typed is XmlPart",
        [
            isinstance(master, pkg.XmlPart),
            isinstance(thumb, pkg.XmlPart),
            isinstance(core, pkg.XmlPart),
        ],
    )
    before = core.blob
    el = core._element
    el.append(m.imp("oxml").parse_xml('<x:extra xmlns:x="urn:x"/>'))
    m.record("typed blob follows tree", core.blob != before)
    m.record("element identity", core._element is el)
    path = f"{out}/blobs.pptx"
    package.save(path)
    with zipfile.ZipFile(path) as z:
        m.record("saved thumb", z.read("docProps/thumbnail.jpeg"))
        m.record("saved core == blob", z.read("docProps/core.xml") == core.blob)
        m.record(
            "saved master == blob",
            z.read("ppt/slideMasters/slideMaster1.xml") == master.blob,
        )
    again = pkg.OpcPackage.open(path)
    m.record(
        "reopened thumb",
        {str(p.partname): len(p.blob) for p in again.iter_parts()}[
            "/docProps/thumbnail.jpeg"
        ],
    )


@scenario
def scn_part_factory_override_restore_error(m, out):
    pkg = classes(m)
    factory = pkg.PartFactory
    loads = []

    class MyPart(pkg.Part):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            loads.append(
                (
                    "MyPart.load",
                    str(partname),
                    content_type,
                    type(package).__name__,
                    len(blob),
                )
            )
            return cls(partname, content_type, package, blob)

        def __init__(self, partname, content_type, package, blob=None):
            super().__init__(partname, content_type, package, blob)
            loads.append(("MyPart.__init__", str(partname)))
            self.marker = "mine"

    class MyXml(pkg.XmlPart):
        def __init__(self, partname, content_type, package, element):
            super().__init__(partname, content_type, package, element)
            loads.append(("MyXml.__init__", str(partname), element.tag))
            self.marker = "xml"

    class Plain(pkg.XmlPart):
        pass

    class Boom(pkg.Part):
        @classmethod
        def load(cls, partname, content_type, package, blob):
            raise ValueError("boom " + str(partname))

    def survey(label, source=DECK):
        loads.clear()
        package = m.attempt(
            label,
            lambda: [
                (
                    str(p.partname),
                    type(p).__name__
                    if getattr(p, "marker", None) or type(p).__module__ == __name__
                    else "registered",
                    getattr(p, "marker", None),
                    isinstance(p, pkg.XmlPart),
                )
                for p in pkg.OpcPackage.open(m.fixture(source)).iter_parts()
                if "media" in str(p.partname)
                or "slideLayout" in str(p.partname)
                or "slideMaster" in str(p.partname)
                or "thumbnail" in str(p.partname)
            ],
        )
        m.record(f"{label} loads", list(loads))
        return package

    original = dict(factory.part_type_for)
    m.record(
        "types of the custom classes",
        [c.__mro__[1].__name__ for c in (MyPart, MyXml, Plain, Boom)],
    )
    m.record(
        "bases",
        [[b.__name__ for b in c.__bases__] for c in (MyPart, MyXml, Plain, Boom)],
    )
    try:
        factory.part_type_for[CT_JPEG] = MyPart
        survey("jpeg to MyPart")
        factory.part_type_for[CT_MASTER] = MyXml
        survey("master to MyXml")
        factory.part_type_for[CT_MASTER] = Plain
        survey("master to Plain")
        factory.part_type_for[CT_MASTER] = Boom
        survey("master to Boom")
        factory.part_type_for[CT_MASTER] = pkg.Part
        survey("master to Part")
        del factory.part_type_for[CT_MASTER]
        survey("master unregistered")
        factory.part_type_for.clear()
        survey("empty registry")
    finally:
        factory.part_type_for.clear()
        factory.part_type_for.update(original)
    survey("restored")
    m.record("restored equal", factory.part_type_for == original)
    m.record("part_cls_for known", factory._part_cls_for(CT_JPEG) is original[CT_JPEG])
    m.record("part_cls_for unknown", factory._part_cls_for("no/such") is pkg.Part)

    class Exploding(dict):
        def __contains__(self, key):
            raise RuntimeError("registry says no")

    saved = factory.part_type_for
    try:
        factory.part_type_for = Exploding()
        survey("registry raises")
    finally:
        factory.part_type_for = saved
    m.record(
        "factory call",
        [
            type(
                factory(
                    m.imp("opc.packuri").PackURI("/a/b.bin"), "no/type", None, b"zz"
                )
            ).__name__,
            factory(
                m.imp("opc.packuri").PackURI("/a/b.bin"), "no/type", None, b"zz"
            ).blob,
        ],
    )
    m.attempt("factory short", factory, "x")


@scenario
def scn_opc_package_graph(m, out):
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    for source in (DECK, "ext-rels.pptx", "lyt-shapes.pptx"):
        package = pkg.OpcPackage.open(m.fixture(source))
        parts = list(package.iter_parts())
        m.record(f"{source} parts", [desc(p) for p in parts])
        m.record(
            f"{source} part identity",
            [a is b for a, b in zip(parts, package.iter_parts())],
        )
        rels = list(package.iter_rels())
        m.record(
            f"{source} rels",
            [(r.rId, r.reltype, r.is_external, r.target_ref) for r in rels],
        )
        m.record(
            f"{source} part rels",
            [
                (
                    str(p.partname),
                    sorted((k, r.reltype, r.target_ref) for k, r in p.rels.items()),
                )
                for p in parts
            ],
        )
        m.record(f"{source} main", str(package.main_document_part.partname))
        m.record(f"{source} package rels", sorted(package._rels))
        m.record(f"{source} rels xml", package._rels.xml)
        m.record(f"{source} part rels xml", [p.rels.xml for p in parts][:4])
        m.record(
            f"{source} next",
            [
                str(package.next_partname(t))
                for t in ("/ppt/slides/slide%d.xml", "/ppt/media/image%d.png")
            ],
        )
        m.record(
            f"{source} target_ref",
            [package.target_ref(r) for r in sorted(package._rels)],
        )
        m.record(
            f"{source} related_part",
            [
                str(package.related_part(r).partname)
                for r in sorted(package._rels)
                if not package._rels[r].is_external
            ],
        )
        m.attempt(
            f"{source} part_related_by thumbnail",
            lambda: str(
                package.part_related_by(
                    "http://schemas.openxmlformats.org/package/2006/relationships/metadata/thumbnail"
                ).partname
            ),
        )
        m.attempt(f"{source} part_related_by none", package.part_related_by, "t:none")
        m.attempt(f"{source} related_part bad", package.related_part, "rId99")
        m.attempt(f"{source} rels getitem", package._rels.__getitem__, "nope")
        m.attempt(
            f"{source} rels contains",
            lambda: ("rId1" in package._rels, 5 in package._rels),
        )
        m.attempt(
            f"{source} rels get",
            lambda: package._rels.get("rId1") is package._rels["rId1"],
        )
        m.attempt(
            f"{source} rels eq", lambda: package._rels == dict(package._rels.items())
        )
        path = f"{out}/{source}"
        package.save(path)
        m.record(f"{source} saved names", zip_names(path))

    package = pkg.OpcPackage.open(m.fixture(DECK))
    extra = pkg.Part(
        PackURI("/ppt/extra.bin"), "application/octet-stream", package, b"extra"
    )
    other = pkg.Part(
        PackURI("/ppt/other.bin"), "application/octet-stream", package, b"other"
    )
    main = package.main_document_part
    m.record(
        "not yet related",
        [str(p.partname) for p in package.iter_parts()].count("/ppt/extra.bin"),
    )
    r1 = main.relate_to(extra, "http://example.com/rt/extra")
    r2 = main.relate_to(other, "http://example.com/rt/extra")
    r3 = main.relate_to(extra, "http://example.com/rt/extra")
    m.record("rIds", [r1, r2, r3])
    m.record(
        "external",
        main.relate_to(
            "http://example.com/ext", "http://example.com/rt/hl", is_external=True
        ),
    )
    m.record(
        "external again",
        main.relate_to(
            "http://example.com/ext", "http://example.com/rt/hl", is_external=True
        ),
    )
    m.record("related", [str(main.related_part(r1).partname), main.target_ref(r1)])
    rel = main.rels[r1]
    m.record(
        "relationship",
        [
            rel.rId,
            rel.reltype,
            rel.is_external,
            str(rel.target_part.partname),
            str(rel.target_partname),
            rel.target_ref,
        ],
    )
    ext = main.rels["rId" + str(len(main.rels))]
    m.record("ext relationship", [ext.is_external, ext.target_ref])
    m.attempt("ext target_part", lambda: ext.target_part)
    m.attempt("ext target_partname", lambda: ext.target_partname)
    m.record("main rels len", len(main.rels))
    m.record("main rels order", list(main.rels))
    m.record("main rels xml", main.rels.xml)
    thumb_rid = next(
        k for k, r in package._rels.items() if r.reltype.endswith("/thumbnail")
    )
    m.record("dropped rid", thumb_rid)
    package.drop_rel(thumb_rid)
    m.attempt("drop again", package.drop_rel, thumb_rid)
    m.record("package rels after drop", sorted(package._rels))
    r_new = package.relate_to(extra, "http://example.com/rt/extra")
    m.record("package relate_to fills the gap", r_new)
    m.record("rels.pop", main.rels.pop(r2).rId)
    m.attempt("rels.pop missing", main.rels.pop, r2)
    m.record("after pop", list(main.rels))
    m.record("next gap", main.relate_to(other, "http://example.com/rt/another"))
    path = f"{out}/graph.pptx"
    package.save(path)
    m.record("graph names", zip_names(path))
    again = pkg.OpcPackage.open(path)
    m.record(
        "graph reopened",
        sorted(
            (str(p.partname), len(p.blob))
            for p in again.iter_parts()
            if "extra" in str(p.partname) or "other" in str(p.partname)
        ),
    )
    m.record(
        "graph reopened main rels",
        sorted(
            (k, r.reltype, r.target_ref)
            for k, r in again.main_document_part.rels.items()
        ),
    )
    stream = io.BytesIO()
    package.save(stream)
    m.record(
        "stream equals file", zipfile.ZipFile(stream).namelist() == zip_names(path)
    )
    m.attempt_with_context(
        "translated stream cleanup", package.save, TranslatedCleanupSink()
    )
    m.attempt("open missing", pkg.OpcPackage.open, f"{out}/nope.pptx")
    m.attempt("open junk", pkg.OpcPackage.open, io.BytesIO(b"not a zip"))
    with open(m.fixture(DECK), "rb") as deck:
        data = deck.read()
    m.attempt(
        "open stream",
        lambda: len(list(pkg.OpcPackage.open(io.BytesIO(data)).iter_parts())),
    )
    m.attempt("package.save to bad path", package.save, f"{out}/no/such/dir/x.pptx")


@scenario
def scn_relationship_value_objects(m, out):
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    rtm = m.imp("opc.constants").RELATIONSHIP_TARGET_MODE
    rel = pkg._Relationship
    for mode, expected in ((rtm.INTERNAL, False), (rtm.EXTERNAL, True), (None, False)):
        m.record(f"is_external {mode}", rel(None, None, None, mode, None).is_external)
    m.record("reltype", rel(None, None, "rt", None, None).reltype)
    m.record("rId", rel(None, "rId42", None, None, None).rId)
    target = pkg.Part(PackURI("/ppt/slideLayouts/slideLayout4.xml"), "ct", None, b"")
    internal = rel("/ppt/slides", "rId1", "rt", rtm.INTERNAL, target)
    m.record("target_part", internal.target_part is target)
    m.record("target_partname", str(internal.target_partname))
    m.record("target_ref", internal.target_ref)
    m.record("_target", internal._target is target)
    external = rel(None, "rId2", "rt", rtm.EXTERNAL, "http://url")
    m.record("external target_ref", external.target_ref)
    m.attempt("external target_part", lambda: external.target_part)
    m.attempt("external target_partname", lambda: external.target_partname)
    m.attempt(
        "internal bad target",
        lambda: rel(None, None, None, rtm.INTERNAL, "x").target_part,
    )
    m.attempt(
        "internal bad target partname",
        lambda: rel(None, None, None, rtm.INTERNAL, "x").target_partname,
    )
    target.partname = PackURI("/ppt/renamed.xml")
    m.record("lazy partname cached", str(internal.target_partname))
    m.record("lazy ref cached", internal.target_ref)
    renamed = rel("/ppt/slides", "rId1", "rt", rtm.INTERNAL, target)
    m.record("fresh sees rename", [str(renamed.target_partname), renamed.target_ref])

    rels = pkg._Relationships("/ppt")
    m.record("empty", [len(rels), list(rels), "rId1" in rels])
    m.record("xml of empty", rels.xml)
    rid = rels.get_or_add("rt:a", target)
    rid2 = rels.get_or_add("rt:b", target)
    rid3 = rels.get_or_add("rt:a", target)
    m.record("rids", [rid, rid2, rid3])
    m.record(
        "ext",
        [
            rels.get_or_add_ext_rel("rt:e", "http://a"),
            rels.get_or_add_ext_rel("rt:e", "http://a"),
            rels.get_or_add_ext_rel("rt:e", "http://b"),
        ],
    )
    m.record(
        "items", [(k, v.reltype, v.is_external, v.target_ref) for k, v in rels.items()]
    )
    m.record(
        "mapping",
        [
            list(rels.keys()),
            len(rels.values()),
            rels.get("rId9"),
            rels == dict(rels.items()),
        ],
    )
    m.attempt("part_with_reltype one", lambda: rels.part_with_reltype("rt:a") is target)
    m.attempt("part_with_reltype none", rels.part_with_reltype, "rt:zz")
    rels.get_or_add("rt:a", pkg.Part(PackURI("/ppt/z.bin"), "ct", None, b""))
    m.attempt("part_with_reltype many", rels.part_with_reltype, "rt:a")
    m.record("xml", rels.xml)
    m.record("pop", rels.pop("rId2").rId)
    m.attempt("pop again", rels.pop, "rId2")
    m.record("gap filled", rels.get_or_add("rt:c", target))
    m.attempt("getitem", rels.__getitem__, "rId77")
    m.attempt("no argument", pkg._Relationships)


TYPES = (
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
    '  <Default Extension="xml" ContentType="application/xml"/>\n'
    '  <Default Extension="PNG" ContentType="image/png"/>\n'
    '  <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>\n'
    '  <Override PartName="/docProps/Core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>\n'
    "</Types>\n"
)
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"


@scenario
def scn_opc_content_type_map(m, out):
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    cls = pkg._ContentTypeMap
    m.record("mro", [c.__name__ for c in cls.__mro__])
    for label, source in (("str", TYPES), ("bytes", TYPES.encode())):
        ct_map = cls.from_xml(source)
        for name in (
            "/ppt/presentation.xml",
            "/PPT/Presentation.XML",
            "/docProps/core.xml",
            "/foo/bar.xml",
            "/foo/bar.png",
            "/FOO/BAR.Png",
            "/foo/bar.jpeg",
            "/!blat/rhumba.1x&",
            "/noext",
        ):
            m.attempt(f"{label} {name}", lambda n=name, c=ct_map: c[PackURI(n)])
        m.attempt(f"{label} str key", lambda c=ct_map: c["/part/name1.xml"])
        m.attempt(f"{label} int key", lambda c=ct_map: c[5])
    m.record(
        "constructed",
        cls({"/a.xml": "x/a"}, {"xml": "x/b"})[PackURI("/a.xml")],
    )
    m.attempt("constructed default", lambda: cls({}, {"xml": "x/b"})[PackURI("/q.xml")])
    for label, bad in (
        (
            "wrong root",
            '<Other xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        ),
        (
            "missing partname",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override ContentType="x"/></Types>',
        ),
        (
            "missing extension",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default ContentType="x"/></Types>',
        ),
        ("unclosed", "<Types"),
        ("empty", ""),
    ):
        m.attempt(label, lambda b=bad: cls.from_xml(b)[PackURI("/x.xml")])
    m.attempt("no arguments", cls)


@scenario
def scn_relationships_load_from_xml(m, out):
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    parse_xml = m.imp("oxml").parse_xml
    package = pkg.OpcPackage("unused")
    one = pkg.Part(PackURI("/ppt/slides/slide1.xml"), "ct", package, b"1")
    two = pkg.Part(PackURI("/ppt/media/image1.png"), "ct", package, b"2")
    parts = {one.partname: one, two.partname: two}
    xml = parse_xml(
        f'<Relationships xmlns="{PR}">'
        f'<Relationship Id="rId1" Type="{RT}slide" Target="slides/slide1.xml"/>'
        f'<Relationship Id="rId2" Type="{RT}image" Target="media/image1.png"/>'
        f'<Relationship Id="rId3" Type="{RT}hyperlink" Target="http://example.com/a" TargetMode="External"/>'
        f'<Relationship Id="rId4" Type="{RT}slide" Target="slides/gone.xml"/>'
        f'<Relationship Id="rId9" Type="{RT}notesSlide" Target="slides/slide1.xml" TargetMode="Internal"/>'
        "</Relationships>"
    )
    rels = pkg._Relationships("/ppt")
    m.record("loaded", rels.load_from_xml("/ppt", xml, parts))
    m.record(
        "entries",
        [(k, r.reltype, r.is_external, r.target_ref) for k, r in rels.items()],
    )
    m.record(
        "targets", [rels["rId1"].target_part is one, rels["rId2"].target_part is two]
    )
    m.record("rId order", list(rels))
    m.record("gap after load", rels.get_or_add(RT + "tags", one))
    m.record("xml", rels.xml)
    xml2 = parse_xml(f'<Relationships xmlns="{PR}"/>')
    rels.load_from_xml("/ppt", xml2, parts)
    m.record("replaced by empty", [len(rels), list(rels)])
    m.attempt(
        "missing Id",
        lambda: pkg._Relationships("/ppt").load_from_xml(
            "/ppt",
            parse_xml(
                f'<Relationships xmlns="{PR}"><Relationship Type="t" Target="slides/slide1.xml"/></Relationships>'
            ),
            parts,
        ),
    )
    m.attempt(
        "missing Target",
        lambda: pkg._Relationships("/ppt").load_from_xml(
            "/ppt",
            parse_xml(
                f'<Relationships xmlns="{PR}"><Relationship Id="rId1" Type="t"/></Relationships>'
            ),
            parts,
        ),
    )
    m.attempt(
        "not a rels element",
        lambda: pkg._Relationships("/ppt").load_from_xml(
            "/ppt", parse_xml("<a/>"), parts
        ),
    )

    rel = parse_xml(
        f'<Relationship xmlns="{PR}" Id="rId5" Type="{RT}slide" Target="slide1.xml"/>'
    )
    built = pkg._Relationship.from_xml("/ppt/slides", rel, parts)
    m.record(
        "from_xml",
        [
            built.rId,
            built.reltype,
            built.is_external,
            built.target_part is one,
            built.target_ref,
        ],
    )
    external = parse_xml(
        f'<Relationship xmlns="{PR}" Id="rId6" Type="{RT}hyperlink" Target="http://x" TargetMode="External"/>'
    )
    built = pkg._Relationship.from_xml("/ppt/slides", external, parts)
    m.record("from_xml external", [built.rId, built.is_external, built.target_ref])
    m.attempt(
        "from_xml missing target part",
        pkg._Relationship.from_xml,
        "/ppt/slides",
        rel,
        {},
    )

    holder = pkg.Part(PackURI("/ppt/h.xml"), "ct", package, b"")
    holder.load_rels_from_xml(xml, parts)
    m.record(
        "part load_rels_from_xml", [(k, r.reltype) for k, r in holder.rels.items()]
    )
    bound = pkg.OpcPackage.open(m.fixture(DECK))
    bound_parts = {p.partname: p for p in bound.iter_parts()}
    layout = next(p for n, p in bound_parts.items() if "slideLayout" in n)
    layout.load_rels_from_xml(
        parse_xml(
            f'<Relationships xmlns="{PR}"><Relationship Id="rId7" Type="{RT}slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'
        ),
        bound_parts,
    )
    m.record(
        "bound reload", [(k, r.reltype, r.target_ref) for k, r in layout.rels.items()]
    )
    m.record("bound reload saved", len(zip_names_of(bound, out, "reload.pptx")))


def zip_names_of(package, out, name):
    path = f"{out}/{name}"
    package.save(path)
    return zip_names(path)


@scenario
def scn_package_class(m, out):
    pkg = classes(m)
    package_module = m.imp("package")
    package = package_module.Package.open(m.fixture(DECK))
    m.record("mro", [c.__name__ for c in package_module.Package.__mro__])
    part = package.presentation_part
    m.record("presentation_part", str(part.partname))
    m.record("is main_document_part", part is package.main_document_part)
    m.record(
        "via part_related_by",
        part
        is package.part_related_by(
            m.imp("opc.constants").RELATIONSHIP_TYPE.OFFICE_DOCUMENT
        ),
    )
    m.attempt("set presentation_part", setattr, package, "presentation_part", 1)
    empty = package_module.Package("unused")
    m.attempt("empty presentation_part", lambda: empty.presentation_part)
    m.attempt("empty rels", lambda: len(empty._rels))
    m.record("open via classmethod type", type(package).__name__)
    m.record(
        "OpcPackage.open returns subclass",
        type(pkg.OpcPackage.open(m.fixture(DECK))).__name__,
    )


@scenario
def scn_opc_serialized(m, out):
    serialized = m.imp("opc.serialized")
    spec = m.imp("opc.spec")
    pkg = classes(m)
    PackURI = m.imp("opc.packuri").PackURI
    m.record("default_content_types", [list(t) for t in spec.default_content_types])
    m.record("image_content_types", dict(spec.image_content_types))
    deck = m.fixture(DECK)
    with open(deck, "rb") as fh:
        data = fh.read()
    directory = f"{tempfile.mkdtemp()}/expanded"
    with zipfile.ZipFile(deck) as z:
        z.extractall(directory)
    for label, source in (
        ("path", deck),
        ("stream", io.BytesIO(data)),
        ("dir", directory),
    ):
        reader = serialized.PackageReader(source)
        m.record(
            f"{label} contains",
            [
                PackURI("/[Content_Types].xml") in reader,
                PackURI("/ppt/presentation.xml") in reader,
                PackURI("/nope.xml") in reader,
                "/ppt/presentation.xml" in reader,
            ],
        )
        m.record(f"{label} content types", reader[PackURI("/[Content_Types].xml")][:40])
        m.attempt(f"{label} missing", reader.__getitem__, PackURI("/nope.xml"))
        m.record(
            f"{label} rels_xml_for package", len(reader.rels_xml_for(PackURI("/")))
        )
        m.record(
            f"{label} rels_xml_for none",
            reader.rels_xml_for(PackURI("/docProps/core.xml")),
        )
        m.record(
            f"{label} rels_xml_for presentation",
            len(reader.rels_xml_for(PackURI("/ppt/presentation.xml"))),
        )
    phys = serialized._PhysPkgReader
    m.record("factory dir", type(phys.factory(directory)).__name__)
    m.record("factory path", type(phys.factory(deck)).__name__)
    m.record("factory stream", type(phys.factory(io.BytesIO(data))).__name__)
    m.attempt("factory missing", phys.factory, f"{out}/missing.pptx")
    m.attempt("factory not a package", phys.factory, __file__)
    m.attempt("abstract contains", phys().__contains__, PackURI("/x"))
    m.attempt("abstract getitem", phys().__getitem__, PackURI("/x"))
    m.attempt(
        "zip reader bad file",
        lambda: serialized._ZipPkgReader(io.BytesIO(b"junk"))[PackURI("/x")],
    )

    package = pkg.OpcPackage.open(deck)
    parts = tuple(package.iter_parts())
    target = f"{out}/written.pptx"
    serialized.PackageWriter.write(target, package._rels, parts)
    with zipfile.ZipFile(target) as z:
        m.record("written names", z.namelist())
        m.record("written content types", z.read("[Content_Types].xml"))
        m.record("written rels", z.read("_rels/.rels"))
    stream = io.BytesIO()
    serialized.PackageWriter.write(stream, package._rels, parts)
    m.record("stream names", zipfile.ZipFile(stream).namelist())
    m.record("content types xml", str(serialized._ContentTypesItem.xml_for(parts).xml))
    phys_writer = serialized._PhysPkgWriter
    m.record("writer factory", type(phys_writer.factory(io.BytesIO())).__name__)
    m.attempt("abstract write", phys_writer().write, PackURI("/x"), b"")
    sink = io.BytesIO()
    with serialized._ZipPkgWriter(sink) as writer:
        writer.write(PackURI("/a/b.txt"), b"hello")
    m.record("zip writer", zipfile.ZipFile(sink).read("a/b.txt"))
    m.attempt(
        "writer failure",
        serialized.PackageWriter.write,
        f"{out}/no/dir/x.pptx",
        package._rels,
        parts,
    )


REL_ITER_OPS = ("next", "pop0", "popN", "pop1", "popX", "add")


def _rels_iteration_run(m, make, ops, counter):
    rels = make()
    it = iter(rels)
    seen = []
    for op in ops:
        try:
            if op == "next":
                seen.append(next(it))
            elif op == "add":
                counter[0] += 1
                seen.append(
                    ("add", rels.get_or_add_ext_rel("t:it", f"http://x/{counter[0]}"))
                )
            else:
                keys = list(rels)
                key = {
                    "pop0": keys[:1],
                    "popN": keys[-1:],
                    "pop1": keys[1:2],
                    "popX": ["rIdMissing"],
                }[op]
                seen.append(("pop", rels.pop(key[0]).rId if key else None))
        except Exception as exc:  # noqa: BLE001
            seen.append((type(exc).__name__, str(exc)))
    return seen


def _rels_iteration_cases():
    import itertools
    import random

    for n in range(5):
        for length in range(4):
            for ops in itertools.product(REL_ITER_OPS, repeat=length):
                yield n, ops
    rng = random.Random(20261122)
    for _ in range(300):
        yield (
            rng.randrange(2, 8),
            tuple(
                rng.choices(
                    REL_ITER_OPS, weights=(5, 2, 2, 1, 1, 3), k=rng.randrange(6, 16)
                )
            ),
        )


def _rels_factories(m, pkg):
    packuri = m.imp("opc.packuri")
    package = pkg.OpcPackage.open(m.fixture(DECK))
    made = [0]

    def standalone(n):
        def make():
            rels = pkg._Relationships("/ppt")
            for i in range(n):
                rels.get_or_add_ext_rel("t:it", f"http://seed/{i}")
            return rels

        return make

    def bound(n):
        def make():
            made[0] += 1
            part = pkg.Part(
                packuri.PackURI(f"/ppt/iter{made[0]}.bin"),
                "application/octet-stream",
                package,
                b"",
            )
            for i in range(n):
                part.rels.get_or_add_ext_rel("t:it", f"http://seed/{i}")
            return part.rels

        return make

    return {"standalone": standalone, "bound": bound}


@scenario
def scn_rels_iteration_during_mutation(m, out):
    pkg = classes(m)
    factories = _rels_factories(m, pkg)
    counter = [0]
    for n, ops in _rels_iteration_cases():
        for kind, factory in factories.items():
            m.record(
                f"{kind} n={n} {'.'.join(ops)}",
                _rels_iteration_run(m, factory(n), ops, counter),
            )


@scenario
def scn_rels_views_during_mutation(m, out):
    pkg = classes(m)
    factories = _rels_factories(m, pkg)
    counter = [0]
    views = {
        "iter": lambda r: iter(r),
        "keys": lambda r: iter(r.keys()),
        "items": lambda r: iter(r.items()),
        "values": lambda r: iter(r.values()),
    }
    for kind, factory in factories.items():
        for view, open_view in views.items():
            for n in range(1, 5):
                for at in range(n):
                    for action in (
                        "pop-current",
                        "pop-last",
                        "pop-first",
                        "add",
                        "swap",
                    ):
                        rels = factory(n)()
                        seen = []
                        try:
                            for i, entry in enumerate(open_view(rels)):
                                seen.append(entry if view != "values" else entry.rId)
                                if i != at:
                                    continue
                                keys = list(rels)
                                if action == "pop-current":
                                    rels.pop(keys[i])
                                elif action == "pop-last":
                                    rels.pop(keys[-1])
                                elif action == "pop-first":
                                    rels.pop(keys[0])
                                elif action == "add":
                                    counter[0] += 1
                                    rels.get_or_add_ext_rel(
                                        "t:it", f"http://y/{counter[0]}"
                                    )
                                else:
                                    rels.pop(keys[0])
                                    counter[0] += 1
                                    rels.get_or_add_ext_rel(
                                        "t:it", f"http://y/{counter[0]}"
                                    )
                        except Exception as exc:  # noqa: BLE001
                            seen.append((type(exc).__name__, str(exc)))
                        m.record(f"{kind} {view} n={n} at={at} {action}", seen)


@scenario
def scn_rels_iterator_protocol(m, out):
    pkg = classes(m)
    factories = _rels_factories(m, pkg)
    for kind, factory in factories.items():
        rels = factory(3)()
        it = iter(rels)
        m.record(f"{kind} iterator is its own iterator", iter(it) is it)
        m.record(f"{kind} length_hint", __import__("operator").length_hint(it))
        m.record(f"{kind} list", list(it))
        m.record(f"{kind} exhausted stays exhausted", list(it))
        m.record(
            f"{kind} length_hint exhausted", __import__("operator").length_hint(it)
        )
        again = iter(rels)
        next(again)
        m.record(
            f"{kind} length_hint after one", __import__("operator").length_hint(again)
        )
        m.record(f"{kind} keys view reiterates", [list(rels.keys()), list(rels.keys())])


@scenario
def scn_part_factory_loader_results(m, out):
    # Probe, python-pptx 1.0.2 (test.pptx): a `load` that returns a str makes `_load` raise
    # AttributeError after all eleven slide layouts have been loaded; a `__new__` that raises
    # fails the open at the part.
    pkg = classes(m)
    factory = pkg.PartFactory
    CT_LAYOUT = (
        "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"
    )
    events = []

    class NotAPart:
        result = "text"

        @classmethod
        def load(cls, partname, content_type, package, blob):
            events.append(("load", str(partname)))
            return cls.result

    class NewOnly(pkg.Part):
        def __new__(cls, *args, **kwargs):
            events.append(("new", cls.__name__))
            if getattr(cls, "refuse", False):
                raise LookupError("no more of these")
            if m.name == "pptx":
                return super().__new__(cls)
            return super().__new__(cls, *args, **kwargs)

    class NewOnlyXml(pkg.XmlPart):
        def __new__(cls, *args, **kwargs):
            events.append(("new", cls.__name__))
            if m.name == "pptx":
                return super().__new__(cls)
            return super().__new__(cls, *args, **kwargs)

    original = dict(factory.part_type_for)

    def attempt(label, registry, source="test.pptx"):
        events.clear()
        factory.part_type_for.update(registry)

        def run():
            package = pkg.OpcPackage.open(m.fixture(source))
            m.record(f"{label} events after open", list(events))
            return sorted(str(p.partname) for p in package.iter_parts())

        try:
            m.attempt(label, run)
        finally:
            factory.part_type_for.clear()
            factory.part_type_for.update(original)
        m.record(f"{label} events", list(events))

    for result in ("text", None, 5, b"bytes"):
        NotAPart.result = result
        attempt(f"layouts load {result!r}", {CT_LAYOUT: NotAPart})
    attempt("jpeg load str", {CT_JPEG: NotAPart})
    attempt("jpeg __new__ only", {CT_JPEG: NewOnly})
    NewOnly.refuse = True
    attempt("jpeg __new__ refuses", {CT_JPEG: NewOnly})
    NewOnly.refuse = False
    attempt("layouts __new__ only on an XmlPart", {CT_LAYOUT: NewOnlyXml})
    m.record("restored", factory.part_type_for == original)


@scenario
def scn_part_class_finalizers(m, out):
    # Probe, python-pptx 1.0.2 (test.pptx): a registered class with `__del__` is finalized for the
    # thumbnail part when the package goes, whether or not anything asked for the part.
    import gc

    pkg = classes(m)
    factory = pkg.PartFactory
    events = []

    class Dying(pkg.Part):
        def __del__(self):
            events.append("finalized")

    original = dict(factory.part_type_for)
    factory.part_type_for[CT_JPEG] = Dying
    try:
        package = pkg.OpcPackage.open(m.fixture("test.pptx"))
        del package
        gc.collect()
        m.record("unused package", list(events))
        events.clear()
        package = pkg.OpcPackage.open(m.fixture("test.pptx"))
        m.record("parts", len(list(package.iter_parts())))
        del package
        gc.collect()
        m.record("used package", list(events))
    finally:
        factory.part_type_for.clear()
        factory.part_type_for.update(original)


def graph(m, names="abcd"):
    pkg = classes(m)
    uri = m.imp("opc.packuri").PackURI
    package = pkg.OpcPackage("unused")
    parts = {n: pkg.Part(uri(f"/{n}.bin"), "x/y", package, b"1") for n in names}
    return pkg, package, parts


def label_of(item):
    if hasattr(item, "rId"):
        return ["rel", item.rId, item.reltype, item.is_external]
    return ["part", str(item.partname)]


def walk(m, walker, on_step=None, limit=12):
    seen = []
    it = walker()
    for step in range(limit):
        try:
            item = next(it)
        except StopIteration:
            seen.append("stop")
            break
        except Exception as exc:  # noqa: BLE001
            seen.append(f"{type(exc).__name__}: {exc}")
            break
        seen.append(label_of(item))
        if on_step is not None:
            on_step(step, item)
    return seen


@scenario(owner="T30")
def scn_package_walks_see_edits_made_during_the_walk(m, out):
    for name in ("iter_parts", "iter_rels"):

        def fresh():
            _, package, p = graph(m)
            package.relate_to(p["a"], "t/a")
            p["a"].relate_to(p["b"], "t/b")
            p["a"].relate_to("http://example.com", "t/ext", is_external=True)
            return package, p

        package, p = fresh()
        m.record(f"{name} plain", walk(m, getattr(package, name)))

        package, p = fresh()
        it = getattr(package, name)()
        p["b"].relate_to(p["c"], "t/c")
        m.record(f"{name} edit before the first next", [label_of(x) for x in it])

        package, p = fresh()
        m.record(
            f"{name} adds to an unvisited part",
            walk(
                m,
                getattr(package, name),
                lambda step, item: (
                    p["b"].relate_to(p["c"], "t/c") if step == 0 else None
                ),
            ),
        )

        package, p = fresh()
        m.record(
            f"{name} adds to the collection being walked",
            walk(
                m,
                getattr(package, name),
                lambda step, item: (
                    p["a"].relate_to(p["d"], "t/d") if step == 1 else None
                ),
            ),
        )

        package, p = fresh()
        m.record(
            f"{name} adds to the package collection",
            walk(
                m,
                getattr(package, name),
                lambda step, item: (
                    package.relate_to(p["d"], "t/d") if step == 0 else None
                ),
            ),
        )

        package, p = fresh()
        m.record(
            f"{name} removes a relationship ahead",
            walk(
                m,
                getattr(package, name),
                lambda step, item: p["a"].rels.pop("rId2") if step == 1 else None,
            ),
        )

        package, p = fresh()
        m.record(
            f"{name} removes and adds at once",
            walk(
                m,
                getattr(package, name),
                lambda step, item: (
                    (
                        p["a"].rels.pop("rId2"),
                        p["a"].relate_to(p["d"], "t/d"),
                    )
                    if step == 1
                    else None
                ),
            ),
        )

        package, p = fresh()
        p["b"].relate_to(p["a"], "t/back")
        p["b"].relate_to(p["b"], "t/self")
        m.record(f"{name} cycles", walk(m, getattr(package, name)))

        package, p = fresh()
        it = getattr(package, name)()
        m.record(
            f"{name} generator facts",
            [
                type(it).__name__,
                iter(it) is it,
                hasattr(it, "send"),
                hasattr(it, "close"),
            ],
        )
        m.record(f"{name} exhausted", [list(map(label_of, it))[:1]])
        for _ in range(2):
            m.attempt(f"{name} next after the end", next, it)
        it2 = getattr(package, name)()
        m.attempt(f"{name} close first", it2.close)
        m.attempt(f"{name} next after close", next, it2)

        package, p = fresh()
        pkg = classes(m)
        package._rels._rels["rId9"] = pkg._Relationship(
            "/", "rId9", "t/object", "Internal", object()
        )
        m.record(f"{name} object target", walk(m, getattr(package, name)))
        package, p = fresh()
        failing = getattr(package, name)
        it3 = failing()
        next(it3)
        package.relate_to(p["c"], "t/late")
        m.attempt(f"{name} after the first item", lambda: [label_of(x) for x in it3])

    package = classes(m).OpcPackage.open(m.fixture("test.pptx"))
    m.record(
        "deck parts",
        [str(x.partname) for x in package.iter_parts()],
    )
    m.record(
        "deck rels",
        [(x.rId, x.reltype, x.is_external) for x in package.iter_rels()],
    )
    seen = []
    for rel in package.iter_rels():
        seen.append(rel.rId)
        if len(seen) == 3:
            package.relate_to("http://added.example", "t/ext", is_external=True)
            break
    m.record("deck rels after an early stop", seen)
