"""Exercise the timing and numeric parsers on the interpreter running this test."""

import pytest


@pytest.mark.parametrize("node", ["", '<p:cTn id="\U00011f51"/>'])
def test_ck15_timing_tree_matches_same_minor_oracle(node):
    from pptx.oxml import parse_xml as oracle_parse
    from rusty_pptx.oxml import parse_xml as candidate_parse

    xml = (
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        f"<p:timing><p:childTnLst>{node}</p:childTnLst></p:timing></p:sld>"
    )

    def result(parse):
        tree = parse(xml)
        timing = tree.xpath(".//p:childTnLst")[0]
        try:
            return ("value", timing._next_cTn_id)
        except ValueError as error:
            return (type(error).__name__, str(error))

    assert result(candidate_parse) == result(oracle_parse)
