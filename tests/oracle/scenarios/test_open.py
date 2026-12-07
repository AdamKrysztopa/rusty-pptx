from tests.oracle.harness import scenario


@scenario
def scn_open_minimal(m, out):
    prs = m.root.Presentation(m.fixture("minimal.pptx"))
    m.record("slide_width", prs.slide_width)
    m.record("slide_count", len(prs.slides))
    prs.save(f"{out}/minimal.pptx")
    return prs.slide_height
