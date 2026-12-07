"""`pptx.oxml.theme.CT_OfficeStyleSheet.new_default`: the default theme element."""

from tests.oracle.harness import scenario


@scenario
def scn_theme_new_default(m, out):
    theme = m.imp("oxml.theme").CT_OfficeStyleSheet
    first = theme.new_default()
    second = theme.new_default()
    m.record("tag", first.tag)
    m.record("xml", str(first.xml))
    m.record("names", [first.get("name"), [child.tag for child in first]])
    m.record(
        "independent elements",
        first is not second and str(first.xml) == str(second.xml),
    )
    m.record("no parent", first.getparent())
