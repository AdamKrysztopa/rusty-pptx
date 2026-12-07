"""Notes: `Slide.notes_slide` / `has_notes_slide`, `Presentation.notes_master`, the notes parts and
their creation, `NotesSlide` members, the notes shape collections and placeholders."""

import inspect
import types

from tests.oracle.harness import scenario

NOTES = "sld-notes.pptx"
PRS_NOTES = "prs-notes.pptx"
PLAIN = "sld-slides.pptx"
SLIDE = "sld-slide.pptx"
INHERIT = "ph-inherit-props.pptx"


def parts_of(prs):
    """Part names with their content type and the class of the part that holds each."""
    return sorted(
        [str(part.partname), part.content_type, type(part).__name__]
        for part in prs.part.package.iter_parts()
    )


def rels(part):
    return sorted(
        (
            rid,
            rel.reltype.rsplit("/", 1)[-1],
            rel.is_external,
            rel.target_ref if rel.is_external else str(rel.target_part.partname),
        )
        for rid, rel in part.rels.items()
    )


def shape_facts(shape):
    facts = [type(shape).__name__, shape.shape_id, shape.name]
    if shape.is_placeholder:
        fmt = shape.placeholder_format
        facts += [fmt.type, fmt.idx]
    return facts


def notes_facts(notes):
    return [
        type(notes).__name__,
        str(notes.part.partname),
        type(notes.part).__name__,
        [shape_facts(s) for s in notes.shapes],
        [shape_facts(s) for s in notes.placeholders],
        None
        if notes.notes_placeholder is None
        else shape_facts(notes.notes_placeholder),
        None
        if notes.notes_text_frame is None
        else [type(notes.notes_text_frame).__name__, notes.notes_text_frame.text],
    ]


def plain_signature(callable_):
    return [
        [p.name, str(p.kind), repr(p.default)]
        for p in inspect.signature(callable_).parameters.values()
    ]


def kind(owner, name):
    found = type(inspect.getattr_static(owner, name)).__name__
    return {
        "function": "method",
        "method_descriptor": "method",
        "classmethod_descriptor": "classmethod",
    }.get(found, found)


def xml_of(el):
    return str(el.xml)


@scenario
def scn_notes_read_before_create(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    slide = prs.slides[0]
    m.record(
        "before",
        [
            slide.has_notes_slide,
            slide.part.has_notes_slide,
            parts_of(prs),
            rels(slide.part),
            rels(prs.part),
        ],
    )
    m.record("has again", [slide.has_notes_slide, parts_of(prs) == parts_of(prs)])
    notes = slide.notes_slide
    m.record("created", notes_facts(notes))
    m.record(
        "created parts",
        [parts_of(prs), rels(slide.part), rels(prs.part), rels(notes.part)],
    )
    m.record(
        "created identity",
        [
            slide.notes_slide is notes,
            slide.part.notes_slide is notes,
            notes.part.notes_slide is notes,
            slide.has_notes_slide,
            prs.notes_master is prs.notes_master,
            prs.notes_master is notes.part.notes_master,
            prs.part.notes_master is prs.notes_master,
            prs.part.notes_master_part
            is notes.part.part_related_by(
                m.imp("opc.constants").RELATIONSHIP_TYPE.NOTES_MASTER
            ),
        ],
    )
    m.record("notes slide xml", xml_of(notes._element))
    m.record("notes master xml", xml_of(prs.notes_master._element))
    other = prs.slides[1]
    m.record("other slide untouched", [other.has_notes_slide, rels(other.part)])
    notes.notes_text_frame.text = "foobar"
    m.record(
        "text set",
        [notes.notes_text_frame.text, xml_of(notes.notes_placeholder.element)],
    )
    prs.save(f"{out}/notes-created.pptx")
    again = m.root.Presentation(f"{out}/notes-created.pptx")
    m.record(
        "reopened",
        [
            again.slides[0].has_notes_slide,
            again.slides[1].has_notes_slide,
            notes_facts(again.slides[0].notes_slide),
            parts_of(again),
        ],
    )


@scenario
def scn_notes_master_created_by_the_presentation(m, out):
    prs = m.root.Presentation(m.fixture(PLAIN))
    m.record("before", [parts_of(prs), rels(prs.part)])
    master = prs.notes_master
    m.record(
        "master",
        [
            type(master).__name__,
            [c.__name__ for c in type(master).__mro__],
            type(master.part).__name__,
            str(master.part.partname),
            master.name,
            [shape_facts(s) for s in master.shapes],
            [shape_facts(s) for s in master.placeholders],
            master.part.notes_master is master,
            prs.notes_master is master,
        ],
    )
    m.record("master parts", [parts_of(prs), rels(prs.part), rels(master.part)])
    m.record("master xml", xml_of(master._element))
    theme = master.part.part_related_by(m.imp("opc.constants").RELATIONSHIP_TYPE.THEME)
    m.record("theme", [str(theme.partname), type(theme).__name__, theme.content_type])
    m.record("theme xml", xml_of(theme._element))
    m.record("slide has notes", [s.has_notes_slide for s in prs.slides])
    prs.save(f"{out}/notes-master-only.pptx")
    again = m.root.Presentation(f"{out}/notes-master-only.pptx")
    m.record("reopened", [parts_of(again), again.notes_master.part is not None])


@scenario
def scn_notes_shared_master(m, out):
    prs = m.root.Presentation(m.fixture(PLAIN))
    first = prs.slides[0].notes_slide
    second = prs.slides[1].notes_slide
    third = prs.slides[2].notes_slide
    m.record(
        "parts",
        [
            parts_of(prs),
            [str(n.part.partname) for n in (first, second, third)],
            first.part.notes_master is second.part.notes_master,
            first.part.notes_master is prs.notes_master,
            first.part.part_related_by(m.imp("opc.constants").RELATIONSHIP_TYPE.SLIDE)
            is prs.slides[0].part,
        ],
    )
    m.record("rels", [rels(n.part) for n in (first, second, third)])
    m.record(
        "shape ids", [[s.shape_id for s in n.shapes] for n in (first, second, third)]
    )
    for idx, notes in enumerate((first, second, third)):
        notes.notes_text_frame.text = f"notes {idx}"
    m.record("texts", [n.notes_text_frame.text for n in (first, second, third)])
    prs.save(f"{out}/notes-shared.pptx")
    again = m.root.Presentation(f"{out}/notes-shared.pptx")
    m.record(
        "reopened",
        [
            [s.notes_slide.notes_text_frame.text for s in again.slides],
            parts_of(again),
            again.slides[0].notes_slide.part.notes_master
            is again.slides[2].notes_slide.part.notes_master,
        ],
    )
    for slide in again.slides:
        slide.notes_slide.notes_text_frame.text += "!"
    again.save(f"{out}/notes-edited.pptx")


@scenario
def scn_notes_existing_deck(m, out):
    for name in (NOTES, PRS_NOTES, INHERIT):
        prs = m.root.Presentation(m.fixture(name))
        m.record(f"{name} parts", parts_of(prs))
        m.record(f"{name} has", [s.has_notes_slide for s in prs.slides])
        for idx, slide in enumerate(prs.slides):
            label = f"{name} {idx}"
            if slide.has_notes_slide:
                notes = slide.notes_slide
                m.record(f"{label} notes", notes_facts(notes))
                m.record(
                    f"{label} classes",
                    [
                        type(notes.shapes).__name__,
                        type(notes.placeholders).__name__,
                        [type(p).__name__ for p in notes.placeholders],
                        [type(p).__name__ for p in notes.shapes],
                        notes.shapes is notes.shapes,
                        notes.placeholders is notes.placeholders,
                        notes.part.notes_master is prs.notes_master,
                    ],
                )
                m.record(f"{label} name", [notes.name, notes.part.name])
            else:
                m.record(f"{label} before", [rels(slide.part), parts_of(prs)])
                notes = slide.notes_slide
                m.record(f"{label} created", notes_facts(notes))
                m.record(f"{label} parts after", parts_of(prs))
        master = prs.notes_master
        m.record(
            f"{name} master",
            [
                type(master).__name__,
                [shape_facts(s) for s in master.shapes],
                [shape_facts(s) for s in master.placeholders],
                master.part.notes_master is master,
                master.name,
            ],
        )
        prs.save(f"{out}/{name}")


@scenario
def scn_notes_slide_members(m, out):
    prs = m.root.Presentation(m.fixture(NOTES))
    notes = prs.slides[0].notes_slide
    master = prs.notes_master
    shapes = notes.shapes
    m.record(
        "ph_basename",
        [
            [
                member.name,
                shapes.ph_basename(member) if member.name in _KNOWN else "-",
            ]
            for member in _members(m)
        ],
    )
    for member in _members(m):
        if member.name not in _KNOWN:
            m.attempt(f"basename {member.name}", shapes.ph_basename, member)
    m.attempt("basename None", shapes.ph_basename, None)
    m.attempt("basename list", shapes.ph_basename, [])
    m.attempt("basename no args", shapes.ph_basename)
    m.attempt("basename kw", lambda: shapes.ph_basename(ph_type=_members(m)[0]))
    m.attempt("basename kw wrong", lambda: shapes.ph_basename(type=1))
    m.attempt("basename two", shapes.ph_basename, 1, 2)
    m.record("basename signature", plain_signature(type(shapes).ph_basename))
    m.record("clone signature", plain_signature(type(notes).clone_master_placeholders))
    m.attempt("clone no args", notes.clone_master_placeholders)
    m.attempt("clone two", notes.clone_master_placeholders, master, master)
    m.attempt("clone kw", notes.clone_master_placeholders, notes_master=master)
    m.record("after clone kw", [shape_facts(s) for s in shapes])
    m.attempt("clone None", notes.clone_master_placeholders, None)
    m.attempt("clone object", notes.clone_master_placeholders, object())
    fake = types.SimpleNamespace(placeholders=[])
    m.attempt("clone empty", notes.clone_master_placeholders, fake)
    m.record("after clone empty", [shape_facts(s) for s in shapes])
    m.attempt(
        "clone reversed",
        lambda: notes.clone_master_placeholders(
            types.SimpleNamespace(
                placeholders=list(reversed(list(master.placeholders)))
            )
        ),
    )
    m.record("after clone reversed", [shape_facts(s) for s in shapes])
    m.record("xml after clones", xml_of(notes._element))
    fresh = prs.slides[1].notes_slide
    m.record("clone count", [len(list(fresh.shapes)), len(list(fresh.placeholders))])
    fresh.clone_master_placeholders(master)
    m.record("clone again", [shape_facts(s) for s in fresh.shapes])
    prs.save(f"{out}/notes-members.pptx")


def _members(m):
    return list(m.imp("enum.shapes").PP_PLACEHOLDER)


_KNOWN = {"BODY", "DATE", "FOOTER", "HEADER", "SLIDE_IMAGE", "SLIDE_NUMBER"}


@scenario
def scn_notes_placeholder_removed_or_missing(m, out):
    prs = m.root.Presentation(m.fixture(NOTES))
    notes = prs.slides[0].notes_slide
    body = notes.notes_placeholder
    m.record("body", [shape_facts(body), body.text_frame.text])
    body.element.getparent().remove(body.element)
    m.record(
        "removed",
        [
            notes.notes_placeholder,
            notes.notes_text_frame,
            [shape_facts(s) for s in notes.placeholders],
        ],
    )
    master = prs.notes_master
    for shape in list(master.placeholders):
        if shape.placeholder_format.type == m.imp("enum.shapes").PP_PLACEHOLDER.BODY:
            shape.element.getparent().remove(shape.element)
    m.record("master without body", [shape_facts(s) for s in master.placeholders])
    fresh = prs.slides[1].notes_slide
    m.record(
        "fresh notes slide",
        [
            [shape_facts(s) for s in fresh.shapes],
            fresh.notes_placeholder,
            fresh.notes_text_frame,
        ],
    )
    prs.save(f"{out}/notes-no-body.pptx")
    again = m.root.Presentation(f"{out}/notes-no-body.pptx")
    m.record(
        "reopened",
        [
            [s.notes_slide.notes_placeholder is None for s in again.slides],
            [s.notes_slide.notes_text_frame is None for s in again.slides],
        ],
    )


@scenario
def scn_notes_slide_factories_and_collections(m, out):
    prs = m.root.Presentation(m.fixture(NOTES))
    notes = prs.slides[0].notes_slide
    shapetree = m.imp("shapes.shapetree")
    placeholder = m.imp("shapes.placeholder")
    m.record(
        "placeholder class",
        [
            placeholder.NotesSlidePlaceholder.__module__.split(".", 1)[1],
            placeholder.NotesSlidePlaceholder.__name__,
        ],
    )
    for cls in (
        shapetree.NotesSlideShapes,
        shapetree.NotesSlidePlaceholders,
        m.imp("slide").NotesSlide,
        m.imp("slide").NotesMaster,
        m.imp("parts.slide").NotesSlidePart,
        m.imp("parts.slide").NotesMasterPart,
    ):
        m.record(
            f"{cls.__name__} class",
            [
                [k.__name__ for k in cls.__mro__],
                cls.__module__.split(".", 1)[1],
                cls.__qualname__,
                cls.__doc__ is not None,
                plain_signature(cls) if "Part" not in cls.__name__ else "-",
            ],
        )
    factory = shapetree._NotesSlideShapeFactory
    m.record("factory", [factory.__name__, plain_signature(factory)])
    for idx, shape in enumerate(notes.shapes):
        built = factory(shape.element, notes.shapes)
        m.record(
            f"factory {idx}",
            [type(built).__name__, built == shape, built._parent is notes.shapes],
        )
    plain = m.root.Presentation(m.fixture(PLAIN))
    plain_notes = plain.slides[0].notes_slide
    pic = m.imp("oxml").parse_xml(
        '<p:sp xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'
        ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        '<p:nvSpPr><p:cNvPr id="40" name="x"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/></p:sp>'
    )
    m.record("factory plain sp", type(factory(pic, plain_notes.shapes)).__name__)
    m.attempt("factory none", factory, None, plain_notes.shapes)
    m.attempt("factory no args", factory)
    m.attempt("factory one arg", factory, pic)
    m.attempt(
        "factory kw",
        lambda: type(factory(shape_elm=pic, parent=plain_notes.shapes)).__name__,
    )
    shapes = notes.shapes
    placeholders = notes.placeholders
    m.record(
        "collections",
        [
            len(shapes),
            len(placeholders),
            [type(shapes[i]).__name__ for i in range(len(shapes))],
            [type(p).__name__ for p in placeholders],
            shapes._parent is notes,
            shapes._spTree is notes._element.spTree,
            placeholders._parent is notes,
            shapes.turbo_add_enabled,
        ],
    )
    m.attempt(
        "factory methods",
        lambda: [type(shapes._shape_factory(s.element)).__name__ for s in shapes],
    )
    m.attempt(
        "placeholder factory methods",
        lambda: [type(placeholders._shape_factory(s.element)).__name__ for s in shapes],
    )
    m.attempt(
        "is_member_elm",
        lambda: [placeholders._is_member_elm(s.element) for s in shapes],
    )
    m.attempt("add_textbox", lambda: shapes.add_textbox(0, 0, 100, 100))
    m.record("after add", [shape_facts(s) for s in shapes])
    prs.save(f"{out}/notes-factories.pptx")


@scenario
def scn_notes_parts_and_classes(m, out):
    prs = m.root.Presentation(m.fixture(NOTES))
    parts = m.imp("parts.slide")
    root = m.root
    m.record(
        "aliases",
        [
            root.NotesMasterPart is parts.NotesMasterPart,
            root.NotesSlidePart is parts.NotesSlidePart,
            parts.NotesMasterPart.__module__.split(".", 1)[1],
            parts.NotesSlidePart.__module__.split(".", 1)[1],
        ],
    )
    m.record(
        "part types",
        [
            type(prs.notes_master.part) is parts.NotesMasterPart,
            type(prs.slides[0].notes_slide.part) is parts.NotesSlidePart,
            isinstance(prs.notes_master.part, parts.BaseSlidePart),
            isinstance(prs.slides[0].notes_slide.part, parts.BaseSlidePart),
            isinstance(prs.slides[0].part, parts.SlidePart),
        ],
    )
    for cls in (parts.NotesMasterPart, parts.NotesSlidePart):
        for name in (
            "create_default",
            "new",
            "_new",
            "_new_theme_part",
            "_add_notes_slide_part",
            "notes_master",
            "notes_slide",
        ):
            if hasattr(cls, name):
                sig = None
                try:
                    sig = plain_signature(getattr(cls, name))
                except (TypeError, ValueError):
                    sig = "-"
                m.record(f"{cls.__name__}.{name}", [kind(cls, name), sig])
    slide_part_members = [
        (n, kind(parts.SlidePart, n))
        for n in ("has_notes_slide", "notes_slide", "_add_notes_slide_part")
    ]
    m.record("SlidePart members", slide_part_members)
    pres_part = type(prs.part)
    m.record(
        "PresentationPart members",
        [(n, kind(pres_part, n)) for n in ("notes_master", "notes_master_part")],
    )
    pres = type(prs)
    m.record(
        "Presentation.notes_master",
        [kind(pres, "notes_master")],
    )
    slide = type(prs.slides[0])
    m.record(
        "Slide members",
        [(n, kind(slide, n)) for n in ("has_notes_slide", "notes_slide")],
    )
    notes_slide = type(prs.slides[0].notes_slide)
    m.record(
        "NotesSlide members",
        [
            (n, kind(notes_slide, n))
            for n in (
                "clone_master_placeholders",
                "notes_placeholder",
                "notes_text_frame",
                "placeholders",
                "shapes",
            )
        ],
    )
    m.attempt(
        "assign has_notes_slide", setattr, prs.slides[0], "has_notes_slide", False
    )
    m.attempt("assign notes_slide", setattr, prs.slides[0], "notes_slide", 1)
    m.attempt("assign notes_master", setattr, prs, "notes_master", 1)
    m.attempt("create_default arg errors", parts.NotesMasterPart.create_default)
    m.attempt("NotesSlidePart.new arg errors", parts.NotesSlidePart.new, 1)
    m.attempt(
        "_add_notes_slide_part arg errors",
        parts.NotesSlidePart._add_notes_slide_part,
        1,
        2,
    )
    m.attempt("_new arg errors", parts.NotesMasterPart._new)
    m.attempt("_new_theme_part arg errors", parts.NotesMasterPart._new_theme_part, 1, 2)
    m.attempt(
        "create_default on a stand-in", parts.NotesMasterPart.create_default, object()
    )
    m.attempt("new on a stand-in", parts.NotesSlidePart.new, object(), object())


@scenario
def scn_notes_creation_failures(m, out):
    prs = m.root.Presentation(m.fixture(SLIDE))
    slide = prs.slides[0]
    part = slide.part
    notes_rel = m.imp("opc.constants").RELATIONSHIP_TYPE.NOTES_SLIDE
    m.record("start", [parts_of(prs), rels(part)])
    other = m.root.Presentation(m.fixture(SLIDE))
    m.attempt("part_related_by missing", part.part_related_by, notes_rel)
    original = type(prs.part).notes_master_part

    class Broken(Exception):
        pass

    def boom(self):
        raise Broken("no notes master")

    type(prs.part).notes_master_part = property(boom)
    try:
        m.attempt("create with broken master", lambda: slide.notes_slide)
    finally:
        type(prs.part).notes_master_part = original
    m.record("after broken", [parts_of(prs), rels(part), slide.has_notes_slide])
    m.record("works again", [type(slide.notes_slide).__name__, slide.has_notes_slide])
    m.record("other presentation unaffected", other.slides[0].has_notes_slide)


@scenario
def scn_notes_placeholder_inherits_dimensions(m, out):
    prs = m.root.Presentation(m.fixture(INHERIT))
    for idx, slide in enumerate(prs.slides):
        notes = slide.notes_slide
        for ph in notes.placeholders:
            label = f"slide {idx} {ph.name}"
            base = ph._base_placeholder
            m.record(
                f"{label} base",
                [
                    None if base is None else [type(base).__name__, base.name],
                    [ph.left, ph.top, ph.width, ph.height],
                    None
                    if base is None
                    else [base.left, base.top, base.width, base.height],
                ],
            )
    notes = prs.slides[0].notes_slide
    body = notes.notes_placeholder
    body.left = 123456
    m.record("direct left", [body.left, body.top, body.width, body.height])
    master = prs.notes_master
    for shape in list(master.placeholders):
        shape.element.getparent().remove(shape.element)
    for ph in notes.placeholders:
        m.attempt(
            f"no master placeholder {ph.name}",
            lambda p=ph: [p._base_placeholder, p.top],
        )
    prs.save(f"{out}/notes-inherit.pptx")
