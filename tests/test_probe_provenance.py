"""Rust parity tests name the probe their expected values came from.

The probe rule ("expected values are pasted from a probe of that exact input, never reasoned out of
the source") recurred three times while it lived only in the oracle-probe skill. A Rust test whose
name claims agreement with a reference (`*_matches_lxml`, `*_like_python`, `*_as_upstream`)
must say where its expectation came from, in a comment above it or in its body: a probe (and its
input), an upstream `file.py:line` / `file.c:line`, a DIV entry, or the committed generator or
expected-values file it reads. GRANDFATHERED only shrinks.
"""

from __future__ import annotations

import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parent.parent
ORACLE_NAME = re.compile(
    r"lxml|libxml|pillow|freetype|python|cpython|pptx|zipfile|openpyxl|xlsxwriter|zlib|upstream|oracle"
)
PROVENANCE = re.compile(
    r"(?i)\bprob(e|ed|es)\b|\b[\w/]+\.(py|c|h):\d+|DIV-\d{3}|expected\.json|_expected\b"
    r"|scripts/gen_\w+\.py"
)
TEST_FN = re.compile(r"^\s*#\[test\]")
FN_NAME = re.compile(r"\bfn (\w+)")

GRANDFATHERED = frozenset(
    {
        "crates/rusty-pptx-core/src/chart/xlsx/num.rs::g16_matches_python",
        "crates/rusty-pptx-core/src/chart/xlsx/num.rs::decimal_g16_matches_python",
        "crates/rusty-pptx-core/src/chart/xlsx/num.rs::invalid_dates_raise_like_python",
        "crates/rusty-pptx-core/src/chart/xlsx/num.rs::ordinal_matches_python",
        "crates/rusty-pptx-core/src/chart/xlsx/tests.rs::dates_match_xlsxwriter_serials",
        "crates/rusty-pptx-core/src/chart/xlsx/url.rs::parse_matches_xlsxwriter",
        "crates/rusty-pptx-core/src/enums/mod.rs::value_lookup_matches_upstream",
        "crates/rusty-pptx-core/src/fonts/metrics.rs::fixed_point_helpers_round_like_freetype",
        "crates/rusty-pptx-core/src/image/tests.rs::probe_matches_pillow",
        "crates/rusty-pptx-core/src/opc/tests.rs::packuri_properties_as_upstream",
        "crates/rusty-pptx-core/src/opc/tests.rs::rels_lookup_errors_as_upstream",
        "crates/rusty-pptx-core/src/opc/tests.rs::open_minimal_walks_graph_as_upstream",
        "crates/rusty-pptx-core/src/opc/tests.rs::first_error_in_upstream_order_wins_under_parallel_reads",
        "crates/rusty-pptx-core/src/opc/tests.rs::custom_xml_classes_parse_then_load_in_upstream_order",
        "crates/rusty-pptx-core/src/opc/tests.rs::partname_templates_format_like_python",
        "crates/rusty-pptx-core/src/opc/tests.rs::shared_headers_follow_the_interpreters_zipfile",
        "crates/rusty-pptx-core/src/opc/tests.rs::format_field_sizes_are_limited_like_cpython",
        "crates/rusty-pptx-core/src/oxml/tests.rs::tuple_values_format_like_python_percent",
        "crates/rusty-pptx-core/src/oxml/tests.rs::big_ints_hex_prefixes_and_reprs_follow_python",
        "crates/rusty-pptx-core/src/py.rs::matches_python_repr_on_probed_values",
        "crates/rusty-pptx-core/src/xml/conform.rs::uris_like_libxml2",
        "crates/rusty-pptx-core/src/xml/name.rs::qn_resolves_every_upstream_prefix",
        "crates/rusty-pptx-core/src/xml/tests.rs::depth_limit_256_like_libxml2",
        "crates/rusty-pptx-core/src/xml/tests.rs::escaping_matches_lxml",
        "crates/rusty-pptx-core/src/xml/tests.rs::entity_nesting_limit_like_libxml2",
        "crates/rusty-pptx-core/src/xml/tree.rs::slice_indices_match_python",
        "crates/rusty-pptx-core/src/xml/tree_tests.rs::insert_in_sequence_upstream_order",
        "crates/rusty-pptx-core/src/xml/tree_tests.rs::shadowed_prefix_rebinding_matches_lxml",
        "crates/rusty-pptx-core/src/xml/tree_tests.rs::rejected_text_still_drops_old_text_like_lxml",
        "crates/rusty-pptx-core/src/xml/tree_tests.rs::pretty_print_follows_libxml2_format_one",
        "crates/rusty-pptx-core/src/xml/xpath/tests.rs::number_to_string_like_libxml2",
        "crates/rusty-pptx-core/src/xml/xpath/tests.rs::string_to_number_like_libxml2",
        "crates/rusty-pptx-core/src/xml/xpath/tests.rs::errors_carry_libxml2_messages_and_stay_lazy",
        "crates/rusty-pptx-core/src/xml/xpath/tests.rs::deep_programs_hit_libxml2_limits",
        "crates/rusty-pptx-core/src/xml/xpath/tests.rs::unions_across_trees_keep_libxml2_merge_order",
        "crates/rusty-pptx-core/tests/font_metrics.rs::collection_face_zero_matches_pillow",
        "crates/rusty-pptx-core/tests/font_metrics.rs::damaged_collection_headers_match_pillow",
        "crates/rusty-pptx-core/tests/font_metrics.rs::cff_faces_match_pillow_where_present",
        "crates/rusty-pptx-core/tests/font_metrics.rs::mini_fonts_match_pillow",
        "crates/rusty-pptx-core/tests/xlsx_differential.rs::every_member_matches_upstream",
        "crates/rusty-pptx-core/tests/xlsx_differential.rs::ranges_match_upstream_writer_refs",
    }
)


FT_ERROR = re.compile(r': FtError = "([^"]+)"')


def oracle_messages(root: pathlib.Path = REPO) -> frozenset[str]:
    """Error texts the font port copies from FreeType, so tests expecting them name a probe."""
    found = set()
    for path in (root / "crates").rglob("*.rs"):
        found.update(FT_ERROR.findall(path.read_text("utf-8")))
    return frozenset(found)


def parity_tests(root: pathlib.Path = REPO):
    """(`path::name`, has provenance) for every Rust test under crates/ that claims agreement
    with a reference by its name, or expects an error text copied from the oracle."""
    messages = oracle_messages(root)
    for path in sorted((root / "crates").rglob("*.rs")):
        lines = path.read_text("utf-8").splitlines()
        for at, line in enumerate(lines):
            if not TEST_FN.match(line):
                continue
            name_at = next(
                (
                    j
                    for j in range(at + 1, min(at + 6, len(lines)))
                    if FN_NAME.search(lines[j])
                ),
                None,
            )
            if name_at is None:
                continue
            name = FN_NAME.search(lines[name_at]).group(1)
            above = []
            k = at - 1
            while k >= 0 and lines[k].lstrip().startswith(("//", "#[")):
                above.append(lines[k])
                k -= 1
            body, depth, started = [], 0, False
            for j in range(name_at, len(lines)):
                body.append(lines[j])
                depth += lines[j].count("{") - lines[j].count("}")
                started = started or "{" in lines[j]
                if started and depth <= 0:
                    break
            text = "\n".join(above + body)
            expects_message = any(f'"{m}"' in "\n".join(body) for m in messages)
            if not (ORACLE_NAME.search(name) or expects_message):
                continue
            yield (
                f"{path.relative_to(root).as_posix()}::{name}",
                bool(PROVENANCE.search(text)),
            )


def test_reference_named_rust_tests_cite_their_probe():
    missing = sorted(
        key for key, ok in parity_tests() if not ok and key not in GRANDFATHERED
    )
    assert not missing, (
        "these tests claim agreement with a reference but name no probe, upstream line, DIV "
        "entry or generator: paste the probe (with its input) beside the expected value\n  "
        + "\n  ".join(missing)
    )


def test_grandfathered_list_only_shrinks():
    state = dict(parity_tests())
    stale = sorted(key for key in GRANDFATHERED if state.get(key) is not False)
    assert not stale, (
        "remove from GRANDFATHERED (gone or now cited):\n  " + "\n  ".join(stale)
    )


def test_a_test_expecting_a_freetype_error_text_is_held_to_the_rule_whatever_its_name(
    tmp_path,
):
    crate = tmp_path / "crates" / "a" / "src"
    crate.mkdir(parents=True)
    (crate / "lib.rs").write_text(
        'pub const E: FtError = "invalid pixel size";\n'
        "#[test]\n"
        "fn plain_name() {\n"
        '    assert_eq!(msg(), "invalid pixel size");\n'
        "}\n"
        "// probe scripts/probe_font_sizes.py\n"
        "#[test]\n"
        "fn cited_name() {\n"
        '    assert_eq!(msg(), "invalid pixel size");\n'
        "}\n"
    )
    assert dict(parity_tests(tmp_path)) == {
        "crates/a/src/lib.rs::plain_name": False,
        "crates/a/src/lib.rs::cited_name": True,
    }
