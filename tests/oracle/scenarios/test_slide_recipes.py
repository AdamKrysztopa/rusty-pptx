"""The slide recipes of the recipe corpus (delete, reorder, duplicate a slide) and the
notes and hyperlink recipes, run as users write them, then saved and compared package-wide.
The snippets are copies of `contracts/recipes.toml`; `tests/test_t29_recipes.py` keeps them equal."""

import copy
import hashlib
import io
import types
import zipfile

from tests.oracle.harness import scenario

DELETE = """for i in range(118,22,-1) :
   rId = prs.slides._sldIdLst[i].rId
   prs.part.drop_rel(rId)
   del prs.slides._sldIdLst[i]"""
REORDER = """def move_slide(self, presentation, old_index, new_index):
        xml_slides = presentation.slides._sldIdLst  # pylint: disable=W0212
        slides = list(xml_slides)
        xml_slides.remove(slides[old_index])
        xml_slides.insert(new_index, slides[old_index])"""
DUPLICATE = """def duplicate_slide(pres, index):
    template = pres.slides[index]
    blank_slide_layout = pres.slide_layouts[6]
    copied_slide = pres.slides.add_slide(blank_slide_layout)
    for shp in template.shapes:
        el = shp.element
        newel = copy.deepcopy(el)
        copied_slide.shapes._spTree.insert_element_before(newel, 'p:extLst')
    for key, value in six.iteritems(template.part.rels):
        if not "notesSlide" in value.reltype:
            copied_slide.part.rels.add_relationship(value.reltype, value._target, value.rId)
    return copied_slide"""
DUPLICATE_1_0 = """for rel in template.part.rels.values():
    if "notesSlide" not in rel.reltype:
        copied_slide.part.rels.get_or_add(rel.reltype, rel._target)"""
SHAPE_HYPERLINK = """@when("I assign {value} to click_action.hyperlink.address")
def when_I_assign_value_to_click_action_hyperlink_address(context, value):
    value = None if value == "None" else value
    context.click_action.hyperlink.address = value"""
NOTES_TEXT = """notes_slide = slide.notes_slide
text_frame = notes_slide.notes_text_frame
text_frame.text = 'foobar'"""

SLIDES = "sld-slides.pptx"
PICTURE = "test-image-jpg-mime.pptx"
POPULATED = "ph-populated-placeholders.pptx"
PPTM = "act-props.pptm"
R_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"


def run(m, code, **names):
    scope = {
        "__builtins__": __builtins__,
        "copy": copy,
        "io": io,
        "types": types,
        "Presentation": m.root.Presentation,
        "six": types.SimpleNamespace(iteritems=lambda mapping: mapping.items()),
        "when": lambda pattern: lambda function: function,
    }
    scope.update(names)
    exec(code, scope)  # noqa: S102  recipes are snippets of user code
    return scope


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


def digest(prs):
    """Member names and content hashes of what `prs` would save, for a package the Open XML
    validator cannot take (it fails on the oracle's copy too), kept out of `out/`."""
    stream = io.BytesIO()
    prs.save(stream)
    with zipfile.ZipFile(stream) as z:
        return sorted(
            [i.filename, hashlib.sha256(z.read(i.filename)).hexdigest()]
            for i in z.infolist()
        )


def slide_line(prs):
    return [[s.slide_id, str(s.part.partname)] for s in prs.slides]


def package_line(prs):
    return sorted(
        [str(p.partname), p.content_type] for p in prs.part.package.iter_parts()
    )


@scenario
def scn_delete_slide_recipe(m, out):
    prs = m.root.Presentation()
    for _ in range(119):
        prs.slides.add_slide(prs.slide_layouts[6])
    m.record("before", [len(prs.slides), len(rels(prs.part))])
    run(m, DELETE, prs=prs)
    m.record(
        "after",
        [len(prs.slides), slide_line(prs), rels(prs.part), len(package_line(prs))],
    )
    buffer = io.BytesIO()
    prs.save(buffer)
    again = m.root.Presentation(io.BytesIO(buffer.getvalue()))
    m.record("reopened", [len(again.slides), slide_line(again), package_line(again)])
    prs.save(f"{out}/deleted.pptx")


@scenario
def scn_delete_slide_without_dropping_the_relationship(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    lst = prs.slides._sldIdLst
    r_id = lst[1].rId
    del lst[1]
    m.record("kept rel", [slide_line(prs), rels(prs.part), package_line(prs)])
    prs.part.drop_rel(r_id)
    m.record("dropped rel", [slide_line(prs), rels(prs.part), package_line(prs)])
    m.attempt("drop again", prs.part.drop_rel, r_id)
    m.attempt(
        "new slide after",
        lambda: [
            prs.slides.add_slide(prs.slide_layouts[0]).slide_id,
            slide_line(prs),
        ],
    )
    m.record("saved", digest(prs))


@scenario
def scn_reorder_slides_recipe(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    before = slide_line(prs)
    scope = run(m, REORDER)
    move = scope["move_slide"]
    m.record("before", before)
    for old, new in ((0, 2), (2, 0), (1, 1), (0, 1), (2, 1)):
        move(None, prs, old, new)
        m.record(
            f"move {old}->{new}", [slide_line(prs), [s.slide_id for s in prs.slides]]
        )
    m.attempt("out of range", move, None, prs, 7, 0)
    m.attempt("insert beyond", move, None, prs, 0, 99)
    m.record("order after errors", slide_line(prs))
    prs.save(f"{out}/reordered.pptx")
    again = m.root.Presentation(f"{out}/reordered.pptx")
    m.record("reopened", [slide_line(again), package_line(again)])


@scenario
def scn_duplicate_slide_original_recipe_raises(m, out):
    prs = m.root.Presentation(m.fixture(POPULATED))
    scope = run(m, DUPLICATE)
    m.attempt("duplicate", scope["duplicate_slide"], prs, 0)
    m.record("state after", [slide_line(prs), len(list(prs.slides[-1].shapes))])


def duplicate_with_relationships(m, prs, index):
    """The recipe a user writes for python-pptx 1.0: copy the shapes, re-create the relationships
    of the template explicitly and return the old-to-new rId map."""
    template = prs.slides[index]
    copied = prs.slides.add_slide(prs.slide_layouts[6])
    for shape in list(copied.shapes):
        shape.element.getparent().remove(shape.element)
    for shape in template.shapes:
        copied.shapes._spTree.insert_element_before(
            copy.deepcopy(shape.element), "p:extLst"
        )
    mapping = {}
    for rel in template.part.rels.values():
        if "notesSlide" in rel.reltype or "slideLayout" in rel.reltype:
            continue
        mapping[rel.rId] = copied.part.rels.get_or_add(rel.reltype, rel._target)
    return template, copied, mapping


@scenario
def scn_duplicate_slide_1_0_recipe_as_written(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE))
    template = prs.slides[0]
    copied_slide = prs.slides.add_slide(prs.slide_layouts[6])
    m.record("before", [rels(template.part), rels(copied_slide.part)])
    run(m, DUPLICATE_1_0, template=template, copied_slide=copied_slide)
    m.record(
        "after",
        [
            rels(template.part),
            rels(copied_slide.part),
            package_line(prs),
            slide_line(prs),
        ],
    )
    prs.save(f"{out}/duplicate-1-0.pptx")


@scenario
def scn_duplicate_slide_plain_shapes(m, out):
    prs = m.root.Presentation(m.fixture(POPULATED))
    template, copied, mapping = duplicate_with_relationships(m, prs, 0)
    m.record(
        "duplicate",
        [
            mapping,
            [type(s).__name__ for s in copied.shapes],
            [s.shape_id for s in copied.shapes],
            [s.name for s in copied.shapes],
            rels(copied.part),
            rels(template.part),
        ],
    )
    m.record("xml", str(copied.shapes._spTree.xml))
    m.record("template xml untouched", str(template.shapes._spTree.xml)[:4000])
    m.record("slides", slide_line(prs))
    prs.save(f"{out}/duplicate-plain.pptx")


@scenario
def scn_duplicate_slide_with_picture(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE))
    template, copied, mapping = duplicate_with_relationships(m, prs, 0)
    embeds = sorted({str(e) for e in copied.shapes._spTree.xpath("//a:blip/@r:embed")})
    m.record("mapping", [mapping, embeds, rels(copied.part), rels(template.part)])
    for old, new in mapping.items():
        for blip in copied.shapes._spTree.xpath(f"//a:blip[@r:embed='{old}']"):
            blip.set(R_EMBED, new)
    pictures = []
    for blip in copied.shapes._spTree.xpath("//a:blip"):
        target = copied.part.related_part(str(blip.get(R_EMBED)))
        pictures.append(
            [
                str(blip.get(R_EMBED)),
                str(target.partname),
                target.content_type,
                target.image.sha1,
            ]
        )
    m.record("pictures", pictures)
    m.record("xml", str(copied.shapes._spTree.xml))
    prs.save(f"{out}/duplicate-picture.pptx")
    again = m.root.Presentation(f"{out}/duplicate-picture.pptx")
    m.record(
        "reopened",
        [
            slide_line(again),
            [rels(s.part) for s in again.slides],
            [
                [
                    sl.part.related_part(str(b.get(R_EMBED))).image.sha1
                    for b in sl.shapes._spTree.xpath("//a:blip")
                ]
                for sl in again.slides
            ],
        ],
    )


@scenario
def scn_duplicate_slide_picture_keeping_the_source_rid(m, out):
    prs = m.root.Presentation(m.fixture(PICTURE))
    template = prs.slides[0]
    copied = prs.slides.add_slide(prs.slide_layouts[6])
    for shape in template.shapes:
        copied.shapes._spTree.insert_element_before(
            copy.deepcopy(shape.element), "p:extLst"
        )
    m.record(
        "copied embeds without a relationship",
        [
            sorted({str(e) for e in copied.shapes._spTree.xpath("//a:blip/@r:embed")}),
            rels(copied.part),
        ],
    )
    for blip in copied.shapes._spTree.xpath("//a:blip"):
        m.attempt(
            "image of copy",
            lambda b=blip: copied.part.related_part(str(b.get(R_EMBED))).image.sha1,
        )
    prs.save(f"{out}/duplicate-dangling.pptx")


@scenario
def scn_literal_subtree_copy(m, out):
    prs = m.root.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    box = slide.shapes.add_textbox(0, 0, 914400, 914400)
    paragraph = box.text_frame.paragraphs[0]
    for text in (" ", "  two  ", chr(233) + "\t", ""):
        run_ = paragraph.add_run()
        run_.text = text
    paragraph.runs[0].hyperlink.address = "https://example.com/copy"
    source = box.element
    clones = []
    for _ in range(3):
        clone = copy.deepcopy(source)
        slide.shapes._spTree.insert_element_before(clone, "p:extLst")
        clones.append(clone)
    m.record(
        "clones",
        [
            [str(c.xml) == str(source.xml) for c in clones],
            [c is source for c in clones],
            [c.getparent() is source.getparent() for c in clones],
            [len(c.xpath(".//a:t")) for c in clones],
            [[str(t.text) for t in c.xpath(".//a:t")] for c in clones],
            [[str(v) for v in c.xpath(".//a:hlinkClick/@r:id")] for c in clones],
        ],
    )
    m.record("slide xml", str(slide.shapes._spTree.xml))
    m.record("shapes", [[s.shape_id, s.name, s.has_text_frame] for s in slide.shapes])
    m.record("text", [[s.text_frame.text for s in slide.shapes]])
    copy_of_copy = copy.deepcopy(clones[0])
    m.record("copy of copy", [str(copy_of_copy.xml) == str(source.xml)])
    detached = copy.deepcopy(source)
    m.record(
        "detached", [detached.getparent() is None, str(detached.xml) == str(source.xml)]
    )
    prs.save(f"{out}/subtree-copy.pptx")
    again = m.root.Presentation(f"{out}/subtree-copy.pptx")
    m.record(
        "reopened",
        [
            [
                [r.text for r in s.text_frame.paragraphs[0].runs]
                for s in again.slides[0].shapes
            ],
            [str(s.element.xml) for s in again.slides[0].shapes][:2],
        ],
    )


@scenario
def scn_notes_and_hyperlink_recipes(m, out):
    prs = m.root.Presentation(m.fixture(SLIDES))
    slide = prs.slides[0]
    run(m, NOTES_TEXT, slide=slide)
    m.record(
        "notes recipe",
        [slide.notes_slide.notes_text_frame.text, slide.has_notes_slide],
    )
    deck = m.root.Presentation(m.fixture(PPTM))
    click = deck.slides[2].shapes[0].click_action
    scope = run(m, SHAPE_HYPERLINK)
    context = types.SimpleNamespace(click_action=click)
    for value in ("https://example.com/", "None", "mailto:x@example.com"):
        scope["when_I_assign_value_to_click_action_hyperlink_address"](context, value)
        m.record(f"assign {value}", [click.hyperlink.address, click.action])
    prs.save(f"{out}/recipes-notes.pptx")
