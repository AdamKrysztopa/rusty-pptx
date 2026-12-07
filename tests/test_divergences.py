import inspect
import io
import pathlib
import re
import subprocess
import sys
import weakref
from importlib import import_module

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import check_task as ct
import convert_legacy_register as clr
import gen_divergences as gd

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
MERGES = FIXTURES / "divergence-merges"

GOOD = """
id = "DIV-001"
title = "a"
input_class = "synthetic"
owner_task = "T09"
approval = [
  { note = "approved", owner = "owner", date = "2026-11-19" },
  { note = "re-confirmed", owner = "owner", date = "2026-11-20" },
]
delta = "d"
scope = "s"
refs = [
  { kind = "pytest", lane = "hooks", node = "tests/xml/test_x.py::test_a" },
  { kind = "cargo", package = "rusty-pptx-core", target = "lib", path = "xml::tests::b" },
  { kind = "cargo", package = "rusty-pptx-core", target = "test:font_metrics", path = "widths" },
]
"""

PENDING = """
id = "DIV-002"
title = "b"
input_class = "supported"
owner_task = "T20a"
approval = "pending"
due = "T30"
pending_test = "pending (owner T30) `scn_x`"
delta = "d"
scope = "s"
refs = []
"""


def entry_text(ident, title="a"):
    return GOOD.replace('id = "DIV-001"', f'id = "{ident}"').replace(
        'title = "a"', f'title = "{title}"'
    )


def write_register(root, **files):
    """Write contracts/divergences/<id>.toml for each `DIV_001=text` keyword."""
    folder = root / gd.REGISTER_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (folder / f"{name.replace('_', '-')}.toml").write_text(text)


def committed():
    return {e["id"]: e for e in gd.load_entries(REPO)}


def test_committed_register_is_valid_and_the_doc_is_current():
    assert gd.check() is None


def test_adoption_gap_register_covers_stock_elements():
    entry = committed()["DIV-302"]
    assert entry["input_class"] == "supported"
    assert {ref["node"].split("::")[-1] for ref in entry["refs"]} == {
        "test_adoption_gap_exposes_a_second_wrapper_to_another_thread[stock]",
        "test_adoption_gap_exposes_a_second_wrapper_to_another_thread[renamed]",
    }


def test_pillow_divergence_cites_its_implemented_picture_scenario():
    scenario = "scn_add_picture_each_format_and_size_combo"
    evidence = tomllib.loads((REPO / "contracts" / "evidence.toml").read_text())
    assert (
        scenario
        in evidence["evidence"]["pptx.shapes.shapetree._BaseGroupShapes.add_picture"]
    )
    assert {
        "kind": "pytest",
        "lane": "standard",
        "node": f"tests/oracle/scenarios/test_shapes_picture.py::{scenario}",
    } in committed()["DIV-004"]["refs"]


def test_every_migrated_entry_keeps_its_prose():
    entries = gd.load_entries(REPO)
    expected = [
        f"DIV-{n:03}"
        for n in (
            2,
            4,
            5,
            7,
            8,
            *range(11, 15),
            *range(21, 27),
            30,
            41,
            47,
            48,
            52,
            54,
            56,
            57,
            61,
            62,
            63,
            *range(70, 73),
            74,
            80,
            *range(82, 89),
            *range(91, 94),
            *range(96, 100),
            100,
            101,
            102,
            103,
            104,
            125,
            135,
            136,
            140,
            142,
            145,
            200,
            201,
            202,
            220,
            221,
            261,
            280,
            281,
            282,
            283,
            284,
            285,
            286,
            287,
            *range(288, 320),
        )
    ]
    missing = set(expected).difference(entry["id"] for entry in entries)
    assert not missing, sorted(missing)
    doc = (REPO / gd.DOC).read_text("utf-8")
    for entry in entries:
        assert f"- Behaviour: {entry['delta']}\n" in doc
        assert f"- Scope: {entry['scope']}\n" in doc


@pytest.mark.parametrize(
    "required_id",
    [
        "DIV-288",
        "DIV-295",
        "DIV-296",
        "DIV-297",
        "DIV-298",
        "DIV-299",
        "DIV-300",
        *(f"DIV-{number}" for number in range(301, 320)),
    ],
)
def test_register_audit_rejects_missing_required_divergence(monkeypatch, required_id):
    entries = [e for e in gd.load_entries(REPO) if e["id"] != required_id]
    monkeypatch.setattr(gd, "load_entries", lambda root: entries)
    with pytest.raises(AssertionError, match=required_id):
        test_every_migrated_entry_keeps_its_prose()


def _assert_div_299_candidate(observation):
    assert observation == (True, False, True, False)


@pytest.mark.parametrize(
    "observation",
    [
        pytest.param((False, False, True, False), id="late-finalizer"),
        pytest.param((True, False, False, False), id="different-wrapper"),
    ],
)
def test_div_299_check_rejects_wrong_timing_or_wrapper(observation):
    with pytest.raises(AssertionError):
        _assert_div_299_candidate(observation)


def test_div_299_reload_exposes_eager_part_before_registration(monkeypatch):
    def observe(library):
        pptx = import_module(library)
        opc = import_module(f"{library}.opc.package")
        constants = import_module(f"{library}.opc.constants")
        theme_type = constants.CONTENT_TYPE.OFC_THEME
        document_type = constants.RELATIONSHIP_TYPE.OFFICE_DOCUMENT

        stream = io.BytesIO()
        pptx.Presentation().save(stream)
        presentation = pptx.Presentation(stream)
        package = presentation.part.package
        original_part = package.main_document_part
        observed = []
        loading = False

        class Theme(opc.Part):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.constructed = True

        def find_theme():
            return next(
                (
                    part
                    for part in package.iter_parts()
                    if part.content_type == theme_type
                ),
                None,
            )

        class AtRelease:
            def __del__(self):
                theme = find_theme()
                observed.append(
                    (
                        loading,
                        None if theme is None else getattr(theme, "constructed", False),
                        None if theme is None else weakref.ref(theme),
                    )
                )

        for rid in package._rels:
            relationship = package._rels[rid]
            if relationship.reltype == document_type:
                relationship.marker = AtRelease()
                break
        else:
            pytest.fail("the fixture must have an office-document relationship")
        del relationship

        with monkeypatch.context() as patch:
            patch.setitem(opc.PartFactory.part_type_for, theme_type, Theme)
            loading = True
            package._load()
            loading = False
            [(during_reload, inside_marker, inside_theme)] = observed
            theme = find_theme()
            assert isinstance(theme, Theme)
            assert presentation.part is original_part
            return (
                during_reload,
                inside_marker,
                inside_theme is not None and inside_theme() is theme,
                getattr(theme, "constructed", False),
            )

    assert observe("pptx") == (True, None, False, True)
    _assert_div_299_candidate(observe("rusty_pptx"))


def test_div_300_later_eager_loader_reads_an_element_captured_during_reload():
    child = """
from importlib import import_module
from io import BytesIO
import sys

root = sys.argv[1]
pptx = import_module(root)
content_types = import_module(root + ".opc.constants").CONTENT_TYPE
factory = import_module(root + ".opc.package").PartFactory
slide_part = import_module(root + ".parts.slide").SlidePart

presentation = pptx.Presentation()
layout = presentation.slide_layouts[6]
presentation.slides.add_slide(layout)
presentation.slides.add_slide(layout)
stream = BytesIO()
presentation.save(stream)
loaded = pptx.Presentation(stream)
captured = []

class Slide(slide_part):
    @classmethod
    def load(cls, partname, content_type, package, blob):
        if captured:
            print("later loader started", flush=True)
            print("captured XML", "<p:cSld" in captured[0].xml, flush=True)
        part = super().load(partname, content_type, package, blob)
        captured.append(part._element)
        return part

factory.part_type_for[content_types.PML_SLIDE] = Slide
try:
    loaded.part.package._load()
except RuntimeError as error:
    print(type(error).__name__, str(error))
else:
    print("reload returned", len(captured))
"""

    def observe(library):
        return subprocess.check_output(
            [sys.executable, "-I", "-c", child, library], text=True, timeout=45
        ).splitlines()

    assert observe("pptx") == [
        "later loader started",
        "captured XML True",
        "reload returned 2",
    ]
    assert observe("rusty_pptx") == [
        "later loader started",
        "RuntimeError timed out while an element was moving",
    ]


def test_registered_slide_master_loader_returned_metadata(monkeypatch):
    def metadata(library):
        presentation = import_module(library).Presentation
        content_type = import_module(f"{library}.opc.constants").CONTENT_TYPE
        factory = import_module(f"{library}.opc.package").PartFactory
        pack_uri = import_module(f"{library}.opc.packuri").PackURI
        master_type = content_type.PML_SLIDE_MASTER

        class Master(factory.part_type_for[master_type]):
            @classmethod
            def load(cls, partname, content_type, package, blob):
                return super().load(
                    pack_uri("/renamed.xml"), "application/x-changed", package, blob
                )

        stream = io.BytesIO()
        presentation().save(stream)
        with monkeypatch.context() as patch:
            patch.setitem(factory.part_type_for, master_type, Master)
            part = presentation(stream).slide_masters[0].part
        assert isinstance(part, Master)
        return str(part.partname), part.content_type

    assert metadata("pptx") == ("/renamed.xml", "application/x-changed")
    assert metadata("rusty_pptx") == (
        "/ppt/slideMasters/slideMaster1.xml",
        "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
    )


def test_category_leaf_count_getter_source():
    upstream = import_module("pptx.chart.data").Category.leaf_count.fget
    native = import_module("rusty_pptx.chart.data").Category.leaf_count.fget
    assert "def leaf_count(" in inspect.getsource(upstream)
    with pytest.raises(OSError, match="could not get source code"):
        inspect.getsource(native)


def test_one_file_per_divergence_is_the_whole_register():
    assert not (REPO / "contracts" / "divergences.toml").exists()
    assert not (REPO / "contracts" / "legacy").exists()
    names = sorted(p.name for p in (REPO / gd.REGISTER_DIR).iterdir())
    assert names == [f"{e['id']}.toml" for e in gd.load_entries(REPO)]


def test_splitting_the_old_register_keeps_every_entry_field_for_field(tmp_path):
    source = (MERGES / "old-register.toml").read_text("utf-8")
    old = tomllib.loads(source)["divergence"]
    assert len(old) == 27
    entries = clr.split_toml_register(source)
    assert entries == old
    clr.write_entries(entries, tmp_path / gd.REGISTER_DIR)
    assert gd.load_entries(tmp_path) == old
    retired = {
        "DIV-001",
        "DIV-003",
        "DIV-006",
        "DIV-020",
        "DIV-031",
        "DIV-043",
        "DIV-044",
        "DIV-045",
        "DIV-046",
        "DIV-094",
    }
    assert {e["id"] for e in old} - retired <= set(committed())


def test_div023_classification_matches_r28_scope():
    entries = committed()
    assert entries["DIV-023"]["input_class"] == "safety"
    hang = re.compile(
        r"\b(hang|hangs|never terminate|non-termination)\b", re.IGNORECASE
    )
    for ident, entry in entries.items():
        if entry["input_class"] == "supported" and hang.search(
            entry["delta"] + " " + entry["scope"]
        ):
            pytest.fail(
                f"{ident} mentions a hang or non-termination, so R28 class 3 (safety) applies "
                "(the strictest class in an entry's scope wins), not supported"
            )


def test_div041_classification_matches_r28_scope():
    assert committed()["DIV-041"]["input_class"] == "synthetic"


def committed_pytest_refs() -> dict[str, list[str]]:
    by_lane: dict[str, list[str]] = {}
    for entry in gd.load_entries(REPO):
        for ref in entry["refs"]:
            if ref["kind"] == "pytest":
                by_lane.setdefault(ref["lane"], []).append(ref["node"])
    return by_lane


def in_lane(lane):
    """A check that needs `lane`'s environment runs in that lane."""
    marks = [getattr(pytest.mark, lane)] if lane != "standard" else []
    return pytest.param(lane, marks=marks, id=lane)


@pytest.mark.parametrize(
    "lane", [in_lane(lane) for lane in sorted(committed_pytest_refs())]
)
def test_committed_pytest_refs_are_collected_in_their_lane(lane):
    nodes = committed_pytest_refs()[lane]
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "test.py"), lane]
        + ["--collect-only", "-q", *nodes],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]
    for node in nodes:
        assert node in done.stdout, (lane, node)


def test_committed_pytest_refs_name_existing_functions():
    for nodes in committed_pytest_refs().values():
        for node in nodes:
            path, _, name = node.partition("::")
            function = name.split("::")[-1].split("[")[0]
            source = (REPO / path).read_text("utf-8")
            assert re.search(rf"^def {function}\(", source, re.MULTILINE), node


def test_committed_cargo_refs_name_listed_tests():
    for entry in gd.load_entries(REPO):
        for ref in entry["refs"]:
            if ref["kind"] == "cargo":
                known = ct.list_cargo_tests(ref["package"], ref["target"])
                assert ref["path"] in known, ref


def test_render_lists_refs_class_owner_and_approval():
    text = gd.render(
        [gd.parse_entry(GOOD, "DIV-001.toml"), gd.parse_entry(PENDING, "DIV-002.toml")]
    )
    assert "## DIV-001: a\n" in text
    assert (
        "- Test: `tests/xml/test_x.py::test_a`, `cargo:rusty-pptx-core::xml::tests::b` and "
        "`cargo:rusty-pptx-core[test:font_metrics]::widths`\n"
    ) in text
    assert (
        "- Status: approved by owner 2026-11-19; re-confirmed by owner 2026-11-20.\n"
        in text
    )
    assert "- Input class: 2, synthetic corruption.\n" in text
    assert "- Owner task: T20a.\n" in text
    assert "- Test: pending (owner T30) `scn_x`\n" in text
    assert "- Status: owner approval pending (due by T30).\n" in text
    assert text.index("DIV-001") < text.index("DIV-002")


BAD = [
    (GOOD.replace('scope = "s"\n', ""), "missing ['scope']"),
    (GOOD.replace('scope = "s"\n', 'scope = "s"\nnote = "x"\n'), "unknown ['note']"),
    (GOOD.replace('"synthetic"', '"rare"'), "input_class must be one of"),
    (GOOD.replace('owner_task = "T09"', 'owner_task = "nine"'), "owner_task"),
    (GOOD.replace('date = "2026-11-19"', 'date = "soon"'), "approval must be"),
    (GOOD.replace('note = "re-confirmed", ', ""), "approval must be"),
    (GOOD.replace("approval = [", 'approval = "yes"\nold = ['), "unknown ['old']"),
    (
        GOOD.replace("refs = [", 'pending_test = "pending (owner T30) x"\nrefs = ['),
        "exactly one",
    ),
    (
        PENDING.replace('pending_test = "pending (owner T30) `scn_x`"\n', ""),
        "exactly one",
    ),
    (PENDING.replace("pending (owner T30)", "later"), "pending_test must start"),
    (PENDING.replace('due = "T30"\n', ""), "needs due"),
    (GOOD.replace("refs = [", 'due = "T30"\nrefs = ['), "due applies only"),
    (GOOD.replace('lane = "hooks"', 'lane = "fast"'), "unknown lane"),
    (GOOD.replace("tests/xml/test_x.py::test_a", "scn_a"), "not a pytest node id"),
    (GOOD.replace('target = "lib"', 'target = "bench"'), "cargo target"),
    (GOOD.replace('path = "xml::tests::b"', 'path = "b"'), "full Rust test path"),
    (
        GOOD.replace('kind = "cargo", package', 'kind = "rust", package'),
        'kind = "pytest" or "cargo"',
    ),
    (GOOD.replace(', lane = "hooks"', ""), "pytest ref needs exactly"),
    (GOOD.replace('id = "DIV-001"', 'id = "DIV-1"'), "bad divergence id"),
    (GOOD.replace('id = "DIV-001"', 'id = "DIV-002"'), "does not match"),
    (GOOD + "<<<<<<< HEAD\n", "DIV-001.toml"),
    ("", "bad divergence id"),
    (
        GOOD.replace('scope = "s"\n', 'scope = "s"\ntest_note = " "\n'),
        "test_note must be",
    ),
    (
        PENDING.replace('scope = "s"\n', 'scope = "s"\ntest_note = "x"\n'),
        "test_note applies",
    ),
]


@pytest.mark.parametrize("body, fragment", BAD)
def test_malformed_entries_are_rejected_by_name(body, fragment):
    with pytest.raises(gd.RegisterError) as raised:
        gd.parse_entry(body, "DIV-001.toml")
    assert fragment in str(raised.value)


def test_directory_must_hold_only_div_files_and_something(tmp_path):
    with pytest.raises(gd.RegisterError, match="missing"):
        gd.load_entries(tmp_path)
    write_register(tmp_path, DIV_001=GOOD)
    (tmp_path / gd.REGISTER_DIR / "notes.txt").write_text("x")
    with pytest.raises(gd.RegisterError, match="notes.txt"):
        gd.load_entries(tmp_path)
    (tmp_path / gd.REGISTER_DIR / "notes.txt").unlink()
    (tmp_path / gd.REGISTER_DIR / "DIV-001.toml").unlink()
    with pytest.raises(gd.RegisterError, match="no divergence"):
        gd.load_entries(tmp_path)


def test_check_reports_a_stale_doc_and_a_bad_file(tmp_path):
    (tmp_path / "docs").mkdir()
    write_register(tmp_path, DIV_001=GOOD)
    assert "stale" in gd.check(tmp_path)
    (tmp_path / gd.DOC).write_text(gd.render(gd.load_entries(tmp_path)))
    assert gd.check(tmp_path) is None
    write_register(tmp_path, DIV_002=GOOD)
    assert "does not match" in gd.check(tmp_path)


def test_generating_writes_the_doc_from_the_directory(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    write_register(tmp_path, DIV_001=GOOD, DIV_002=PENDING)
    monkeypatch.setattr(gd, "REPO", tmp_path)
    assert gd.main([]) == 0
    assert gd.main(["--check"]) == 0
    text = (tmp_path / gd.DOC).read_text()
    assert text.startswith("# Divergence register\n")
    assert text.index("## DIV-002") < text.index("## DIV-004")


def git(root, *args):
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()


def commit_files(root, files, message="c", remove=()):
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    for name in remove:
        (root / name).unlink()
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


def rel(ident):
    return f"{gd.REGISTER_DIR.as_posix()}/{ident}.toml"


def div(ident, title="a"):
    return {rel(ident): entry_text(ident, title)}


@pytest.fixture
def forked(tmp_path):
    """base holds DIV-001 and DIV-002; branches p1 and p2 start there."""
    git(tmp_path, "init", "-q", "-b", "base")
    commit_files(tmp_path, {**div("DIV-001"), **div("DIV-002", "kept")}, "base")
    for name in ("p1", "p2"):
        git(tmp_path, "switch", "-qc", name, "base")
    git(tmp_path, "switch", "-q", "base")
    return tmp_path


def on(root, branch, files, remove=()):
    git(root, "switch", "-q", branch)
    commit_files(root, files, branch, remove)


def merged_tree(root, **files):
    """Make the working tree the merge result: exactly the DIV files given."""
    for old in (root / gd.REGISTER_DIR).glob("*.toml"):
        old.unlink()
    write_register(root, **files)


BOTH_ORDERS = pytest.mark.parametrize("parents", [["p1", "p2"], ["p2", "p1"]])


@BOTH_ORDERS
def test_merge_check_passes_when_the_merge_keeps_every_file(forked, parents):
    on(forked, "p1", div("DIV-003"))
    on(forked, "p2", div("DIV-004"))
    merged_tree(
        forked,
        DIV_001=entry_text("DIV-001"),
        DIV_002=entry_text("DIV-002", "kept"),
        DIV_003=entry_text("DIV-003"),
        DIV_004=entry_text("DIV-004"),
    )
    assert gd.missing_from_merge(forked, parents) == []


@BOTH_ORDERS
def test_merge_check_reports_a_file_one_parent_added_and_the_merge_dropped(
    forked, parents
):
    on(forked, "p1", div("DIV-003"))
    on(forked, "p2", div("DIV-004"))
    merged_tree(
        forked,
        DIV_001=entry_text("DIV-001"),
        DIV_002=entry_text("DIV-002", "kept"),
        DIV_004=entry_text("DIV-004"),
    )
    lost = gd.missing_from_merge(forked, parents)
    assert len(lost) == 1 and "DIV-003" in lost[0] and "p1" in lost[0]
    merged_tree(
        forked,
        DIV_001=entry_text("DIV-001"),
        DIV_002=entry_text("DIV-002", "kept"),
        DIV_003=entry_text("DIV-003"),
    )
    lost = gd.missing_from_merge(forked, parents)
    assert len(lost) == 1 and "DIV-004" in lost[0] and "p2" in lost[0]


@BOTH_ORDERS
def test_merge_check_reports_a_file_both_parents_hold_that_the_merge_dropped(
    forked, parents
):
    on(forked, "p1", div("DIV-003"))
    on(forked, "p2", div("DIV-004"))
    merged_tree(
        forked,
        DIV_002=entry_text("DIV-002", "kept"),
        DIV_003=entry_text("DIV-003"),
        DIV_004=entry_text("DIV-004"),
    )
    lost = gd.missing_from_merge(forked, parents)
    assert len(lost) == 1 and "DIV-001" in lost[0]


@BOTH_ORDERS
def test_merge_check_accepts_a_deletion_the_other_parent_never_touched(forked, parents):
    on(forked, "p1", div("DIV-003"))
    on(forked, "p2", {}, remove=[rel("DIV-002")])
    merged_tree(forked, DIV_001=entry_text("DIV-001"), DIV_003=entry_text("DIV-003"))
    assert gd.missing_from_merge(forked, parents) == []


@BOTH_ORDERS
def test_merge_check_reports_delete_against_modify_when_the_merge_dropped_it(
    forked, parents
):
    on(forked, "p1", div("DIV-002", "edited"))
    on(forked, "p2", {}, remove=[rel("DIV-002")])
    merged_tree(forked, DIV_001=entry_text("DIV-001"))
    lost = gd.missing_from_merge(forked, parents)
    assert len(lost) == 1
    assert "DIV-002" in lost[0] and "p1 modified" in lost[0] and "p2 deleted" in lost[0]


@BOTH_ORDERS
def test_merge_check_lets_a_human_keep_a_file_deleted_on_one_side(forked, parents):
    on(forked, "p1", div("DIV-002", "edited"))
    on(forked, "p2", {}, remove=[rel("DIV-002")])
    merged_tree(
        forked, DIV_001=entry_text("DIV-001"), DIV_002=entry_text("DIV-002", "edited")
    )
    assert gd.missing_from_merge(forked, parents) == []


@BOTH_ORDERS
def test_merge_check_does_not_judge_file_content(forked, parents):
    on(forked, "p1", div("DIV-002", "one"))
    on(forked, "p2", div("DIV-002", "two"))
    merged_tree(
        forked,
        DIV_001=entry_text("DIV-001"),
        DIV_002=entry_text("DIV-002", "a hand-written third"),
    )
    assert gd.missing_from_merge(forked, parents) == []


@BOTH_ORDERS
def test_merge_check_reports_an_id_both_parents_added_when_the_merge_keeps_one_entry(
    forked, parents
):
    on(forked, "p1", div("DIV-003", "from p1"))
    on(forked, "p2", div("DIV-003", "from p2"))
    base = {
        "DIV_001": entry_text("DIV-001"),
        "DIV_002": entry_text("DIV-002", "kept"),
    }
    merged_tree(forked, **base, DIV_003=entry_text("DIV-003", "from p1"))
    lost = gd.missing_from_merge(forked, parents)
    assert len(lost) == 1 and "from p2" in lost[0] and "renumber" in lost[0]
    merged_tree(
        forked,
        **base,
        DIV_003=entry_text("DIV-003", "from p1"),
        DIV_004=entry_text("DIV-004", "from p2"),
    )
    assert gd.missing_from_merge(forked, parents) == []


def test_merge_check_validates_the_merged_files(forked):
    on(forked, "p1", div("DIV-003"))
    merged_tree(
        forked,
        DIV_001=entry_text("DIV-001"),
        DIV_002=entry_text("DIV-002", "kept"),
        DIV_003="<<<<<<< ours\n" + entry_text("DIV-003") + ">>>>>>> theirs\n",
    )
    with pytest.raises(gd.RegisterError, match="DIV-003.toml"):
        gd.missing_from_merge(forked, ["p1", "p2"])


def test_merge_check_refuses_a_parent_without_a_register_directory(forked):
    on(forked, "p1", {}, remove=[rel("DIV-001"), rel("DIV-002")])
    on(forked, "p2", {"docs/divergences.md": "# old\n"})
    merged_tree(forked, DIV_001=entry_text("DIV-001"))
    with pytest.raises(gd.RegisterError, match="convert_legacy_register"):
        gd.missing_from_merge(forked, ["p1", "p2"])


def test_merge_check_takes_the_parents_of_a_merge_in_progress(
    forked, monkeypatch, capsys
):
    on(forked, "p1", div("DIV-003"))
    on(forked, "p2", div("DIV-004"))
    git(forked, "switch", "-q", "p1")
    git(
        forked,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "merge",
        "--no-commit",
        "--no-ff",
        "p2",
    )
    monkeypatch.setattr(gd, "REPO", forked)
    assert gd.main(["--check-merge"]) == 0
    (forked / rel("DIV-004")).unlink()
    assert gd.main(["--check-merge"]) == 1
    assert "DIV-004" in capsys.readouterr().err
    git(forked, "add", "-A")
    git(forked, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "m")
    assert gd.main(["--check-merge"]) == 1
    assert gd.main(["--check-merge", "HEAD^1", "HEAD^2"]) == 1


def test_merge_check_cli_exit_codes(forked, monkeypatch, capsys):
    on(forked, "p1", div("DIV-003"))
    merged_tree(
        forked, DIV_001=entry_text("DIV-001"), DIV_002=entry_text("DIV-002", "kept")
    )
    monkeypatch.setattr(gd, "REPO", forked)
    assert gd.main(["--check-merge", "p1", "p2"]) == 1
    assert "DIV-003" in capsys.readouterr().err
    write_register(forked, DIV_003=entry_text("DIV-003"))
    assert gd.main(["--check-merge", "p1", "p2"]) == 0


def files_of(entries):
    return {rel(e["id"]): clr.entry_text(e) for e in entries}


def real_merge(tmp_path, doc, fields_file, feat_entries, added):
    """feat holds `feat_entries`; the task branch's markdown register is converted with the
    fields the integrator passes (here taken from the transcription kept as `fields_file`)."""
    transcribed = tomllib.loads(fields_file.read_text("utf-8"))["divergence"]
    keep = ("input_class", "owner_task", "approval", "due", "refs")
    fields = {
        e["id"]: {k: e[k] for k in keep if k in e}
        for e in transcribed
        if e["id"] in added
    }
    converted = clr.entries_from_markdown(doc.read_text("utf-8"), fields, only=added)
    expected = {e["id"]: e for e in transcribed if e["id"] in added}
    for entry in converted:
        bare = {k: v for k, v in entry.items() if k != "status_note"}
        note = entry.get("status_note")
        assert bare == {
            k: v for k, v in expected[entry["id"]].items() if k != "status_note"
        }
        assert note is None or note.startswith("pending;")
    git(tmp_path, "init", "-q", "-b", "base")
    commit_files(tmp_path, {"README": "x"}, "base")
    git(tmp_path, "switch", "-qc", "task")
    commit_files(tmp_path, files_of(converted), "task")
    git(tmp_path, "switch", "-q", "base")
    git(tmp_path, "switch", "-qc", "feat")
    commit_files(tmp_path, files_of(feat_entries), "feat")
    for path, text in {**files_of(feat_entries), **files_of(converted)}.items():
        (tmp_path / path).write_text(text)


T11_ADDED = [f"DIV-{n:03}" for n in range(20, 26)]
FEAT_AT_T11 = {f"DIV-{n:03}" for n in (*range(1, 9), *range(11, 15), 30, 31)}


@pytest.mark.parametrize("parents", [["feat", "task"], ["task", "feat"]])
def test_real_t11_merge_passes_once_its_entries_are_converted(tmp_path, parents):
    old = tomllib.loads((MERGES / "old-register.toml").read_text())["divergence"]
    real_merge(
        tmp_path,
        MERGES / "t11" / "t11.divergences.md",
        MERGES / "t11" / "fields.toml",
        [e for e in old if e["id"] in FEAT_AT_T11],
        T11_ADDED,
    )
    assert gd.missing_from_merge(tmp_path, parents) == []
    (tmp_path / rel("DIV-014")).unlink()
    lost = gd.missing_from_merge(tmp_path, parents)
    assert len(lost) == 1 and "DIV-014" in lost[0]


T22A_ADDED = ["DIV-041", "DIV-043", "DIV-044", "DIV-045", "DIV-046", "DIV-047"]


@pytest.mark.parametrize("parents", [["feat", "task"], ["task", "feat"]])
def test_real_t22a_merge_passes_once_its_entries_are_converted(tmp_path, parents):
    now = gd.load_entries(REPO)
    real_merge(
        tmp_path,
        MERGES / "t22a" / "t22a.divergences.md",
        MERGES / "t22a" / "fields.toml",
        [e for e in now if e["id"] not in T22A_ADDED],
        T22A_ADDED,
    )
    for entry in now:
        (tmp_path / rel(entry["id"])).write_text(clr.entry_text(entry))
    assert gd.missing_from_merge(tmp_path, parents) == []
    (tmp_path / rel("DIV-047")).unlink()
    lost = gd.missing_from_merge(tmp_path, parents)
    assert len(lost) == 1 and "DIV-047" in lost[0]


LEGACY = FIXTURES / "legacy-registers"
APPROVED = re.compile(r"^(.+) by (\w+) (\d{4}-\d\d-\d\d)$")


def approvals_in(status):
    parts = [APPROVED.match(p) for p in status.removesuffix(".").split("; ")]
    if status and all(parts):
        return [{"note": m[1], "owner": m[2], "date": m[3]} for m in parts]
    return None


def legacy_fields(sections):
    """The fields a markdown register lacks, as an integrator would pass them."""
    fields = {}
    for section in sections:
        entry = {"input_class": "supported", "owner_task": "T30"}
        approvals = approvals_in(section.get("status", ""))
        if approvals:
            entry["approval"] = approvals
        else:
            entry["approval"] = "pending"
            entry["due"] = "T30"
        if section["test"].startswith("pending (owner"):
            entry["due"] = "T30"
        else:
            entry["refs"] = [
                {"kind": "pytest", "lane": "standard", "node": token}
                if token.startswith("tests/")
                else {
                    "kind": "cargo",
                    "package": "rusty-pptx-core",
                    "target": "lib",
                    "path": "m::" + token.rsplit("::", 1)[-1],
                }
                for token in re.findall(r"`([^`]+::[^`]+)`", section["test"])
            ]
        fields[section["id"]] = entry
    return fields


@pytest.mark.parametrize("doc", sorted(LEGACY.glob("*.md")), ids=lambda p: p.stem)
def test_legacy_doc_converts_with_its_prose_verbatim(doc, tmp_path):
    text = doc.read_text("utf-8")
    sections = clr.markdown_sections(text)
    assert len(sections) >= 10
    entries = clr.entries_from_markdown(text, legacy_fields(sections))
    assert [e["id"] for e in entries] == [s["id"] for s in sections]
    clr.write_entries(entries, tmp_path / gd.REGISTER_DIR)
    loaded = gd.load_entries(tmp_path)
    assert loaded == entries
    rendered = gd.render(loaded)
    assert len(sections) == len(loaded)
    for section, entry in zip(sections, loaded):
        assert entry["title"] == section["title"]
        assert entry["delta"] == section["behaviour"]
        assert entry["scope"] == section["scope"]
        assert f"## {section['id']}: {section['title']}\n" in rendered
        assert f"- Behaviour: {section['behaviour']}\n" in rendered
        assert f"- Scope: {section['scope']}\n" in rendered
        if section["test"].startswith("pending (owner"):
            assert entry["pending_test"] == section["test"]
            assert f"- Test: {section['test']}\n" in rendered
        elif "test_note" in entry:
            assert entry["test_note"] == section["test"]
            assert f"- Test: {section['test']}\n" in rendered
        else:
            names = [
                t.rsplit("::", 1)[-1]
                for t in re.findall(r"`([^`]+::[^`]+)`", section["test"])
            ]
            assert names and all(
                n in rendered.split(f"## {section['id']}")[1].split("\n- Status")[0]
                for n in names
            )
            assert re.sub(r"`[^`]+`|and|[,.\s]", "", section["test"]) == ""
        if "status" in section:
            assert (
                f"- Status: {section['status']}\n" in rendered
                or f"- Status note: {section['status']}\n" in rendered
            )


def test_legacy_status_prose_is_kept_as_a_status_note_only_when_approval_cannot_say_it():
    text = (LEGACY / "T22c-bca55da.md").read_text("utf-8")
    sections = clr.markdown_sections(text)
    by_id = {
        e["id"]: e for e in clr.entries_from_markdown(text, legacy_fields(sections))
    }
    assert [a["note"] for a in by_id["DIV-007"]["approval"]] == [
        "approved",
        "corrected column range re-confirmed",
    ]
    assert "status_note" not in by_id["DIV-007"]
    assert "status_note" not in by_id["DIV-003"]
    assert by_id["DIV-047"]["approval"] == "pending"
    assert by_id["DIV-047"]["status_note"].startswith("pending; owner unassigned")


DOC = (
    "# Divergence register\n\nintro\n\n## DIV-001: one\n\n- Behaviour: b\n"
    "- Scope: s\n- Test: pending (owner T30) `scn_x`\n\n"
    "## DIV-002: two\n\n- Behaviour: b2\n- Scope: s2\n- Test: `tests/x.py::test_y`\n"
)
NODE = {"kind": "pytest", "lane": "standard", "node": "tests/x.py::test_y"}
FIELDS = {
    "DIV-001": {
        "input_class": "supported",
        "owner_task": "T30",
        "approval": "pending",
        "due": "T30",
    },
    "DIV-002": {
        "input_class": "supported",
        "owner_task": "T30",
        "approval": "pending",
        "due": "T30",
        "refs": [NODE],
    },
}


def test_conversion_never_guesses_a_field_the_markdown_lacks():
    assert len(clr.entries_from_markdown(DOC, FIELDS)) == 2
    for ident, key in (
        ("DIV-001", "input_class"),
        ("DIV-001", "owner_task"),
        ("DIV-001", "approval"),
        ("DIV-001", "due"),
        ("DIV-002", "refs"),
    ):
        short = {
            i: {k: v for k, v in f.items() if (i, k) != (ident, key)}
            for i, f in FIELDS.items()
        }
        with pytest.raises(clr.ConvertError, match=f"{ident}.*{key}"):
            clr.entries_from_markdown(DOC, short)


def test_conversion_refuses_refs_that_the_test_line_does_not_name():
    fields = {
        "DIV-002": {
            **FIELDS["DIV-002"],
            "refs": [{**NODE, "node": "tests/x.py::test_other"}],
        }
    }
    with pytest.raises(clr.ConvertError, match="test_other"):
        clr.entries_from_markdown(DOC, fields, only=["DIV-002"])


HARDWARE = (
    "## DIV-057: hardware-qualified test\n\n- Behaviour: d\n- Scope: s\n"
    "- Test: `tests/x.py::test_main`, run by the CI job `bmi2-job` on an x86-64 runner; "
    "`tests/x.py::test_bmi2` asserts BMI2 support.\n"
)


def hardware_fields(*names):
    return {
        "DIV-057": {
            "input_class": "synthetic",
            "owner_task": "T12",
            "approval": "pending",
            "due": "T30",
            "refs": [
                {"kind": "pytest", "lane": "standard", "node": f"tests/x.py::{n}"}
                for n in names
            ],
        }
    }


def test_conversion_keeps_test_prose_that_says_more_than_the_refs():
    entry = clr.entries_from_markdown(
        HARDWARE, hardware_fields("test_main", "test_bmi2")
    )[0]
    test_line = HARDWARE.split("- Test: ")[1].strip()
    assert entry["test_note"] == test_line
    assert f"- Test: {test_line}\n" in gd.render([entry])


@pytest.mark.parametrize(
    "names, fragment",
    [
        (("test_main",), "unmapped: ['test_bmi2']"),
        (("test_main", "test_bmi2", "test_third"), "extra: ['test_third']"),
        (("test_main", "test_bmi2", "test_bmi2"), "extra"),
    ],
)
def test_conversion_maps_every_test_identifier_of_the_test_line(names, fragment):
    with pytest.raises(clr.ConvertError, match=re.escape(fragment)):
        clr.entries_from_markdown(HARDWARE, hardware_fields(*names))


def test_a_plain_list_of_tests_gets_no_test_note():
    plain = HARDWARE.replace(
        ", run by the CI job `bmi2-job` on an x86-64 runner; ", " and "
    ).replace(" asserts BMI2 support", "")
    entry = clr.entries_from_markdown(plain, hardware_fields("test_main", "test_bmi2"))[
        0
    ]
    assert "test_note" not in entry


def test_conversion_cli_writes_the_chosen_entries_from_command_line_fields(tmp_path):
    doc = tmp_path / "divergences.md"
    doc.write_text(DOC)
    out = tmp_path / "out"
    argv = [
        sys.executable,
        str(REPO / "scripts" / "convert_legacy_register.py"),
        str(doc),
        "--out",
        str(out),
        "--only",
        "DIV-002",
        "--field",
        "*.input_class=supported",
        "--field",
        "*.owner_task=T30",
        "--field",
        "*.approval=pending",
        "--field",
        "*.due=T30",
        "--field",
        'DIV-002.refs=[{kind="pytest", lane="standard", node="tests/x.py::test_y"}]',
    ]
    done = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert [p.name for p in out.iterdir()] == ["DIV-002.toml"]
    assert (
        subprocess.run(argv, capture_output=True, text=True, check=False).returncode
        == 0
    )
    bare = subprocess.run(argv[:5], capture_output=True, text=True, check=False)
    assert bare.returncode != 0 and "input_class" in bare.stderr


def test_conversion_refuses_to_overwrite_a_different_file(tmp_path):
    (tmp_path / "DIV-001.toml").write_text(GOOD)
    entry = gd.parse_entry(GOOD, "DIV-001.toml")
    entry["title"] = "other"
    with pytest.raises(clr.ConvertError, match="DIV-001.toml"):
        clr.write_entries([entry], tmp_path)


def test_div047_owner_and_due():
    entry = committed()["DIV-047"]
    assert entry["owner_task"] == "T22f"
    # approved 2026-11-27: an approved entry carries no due task
    assert entry["approval"] != "pending" and "due" not in entry
