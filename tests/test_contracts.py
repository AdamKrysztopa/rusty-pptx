import ast
import fnmatch
import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = pytest.importorskip("tomli")

REPO = pathlib.Path(__file__).resolve().parent.parent
CONTRACTS = REPO / "contracts"
SCRIPT = REPO / "scripts" / "gen_contracts.py"
sys.path.insert(0, str(REPO / "scripts"))

import check_task

TASK = re.compile(r"^T(09|1[0-9]|2[0-9]|30)$")
DISPOSITION = re.compile(
    r"^(run-unchanged|private-interaction|covered-by:[^\s,]+(,[^\s,]+)*)$"
)
AUTOMATIC_EXCLUSION = re.compile(r"^(fallback\[\d+\]|annotation-only)$")
BEHAVE_ID = re.compile(r"^features/[a-z0-9-]+\.feature:\d+(:\d+)?$")
GLOB_CHARS = set("*?[")


def load_json(name):
    return json.loads((CONTRACTS / name).read_text("utf-8"))


def load_toml(name):
    with open(CONTRACTS / name, "rb") as f:
        return tomllib.load(f)


def test_t30b_408_hand_setter_facts_and_validation():
    from contracts_gen.common import ContractError
    from contracts_gen.oxml import qualified, verify_element_rows, verify_hand_rows

    rows = [r for r in load_json("oxml.json")["rows"] if r["kind"] == "hand"]
    writable = [r for r in rows if r["member_kind"] == "property-rw"]
    assert writable and all("setter" in r for r in writable)
    row = writable[0].copy()
    expected = {
        row["id"]: {
            "kind": row["member_kind"],
            **{
                k: row[k]
                for k in ("signature", "setter", "deleter", "value")
                if k in row
            },
        }
    }
    verify_hand_rows([row], expected)
    del row["setter"]
    with pytest.raises(ContractError, match="setter"):
        verify_hand_rows([row], expected)
    with pytest.raises(ContractError, match="ids"):
        verify_hand_rows([], expected)
    with pytest.raises(ContractError, match="ids"):
        verify_hand_rows([], {})

    class Element:
        pass

    element = {
        "id": qualified(Element),
        "kind": "element",
        "tags": [],
        "bases": [qualified(object)],
        "mro": [],
    }
    verify_element_rows([element], {Element}, {})
    element["bases"] = []
    with pytest.raises(ContractError, match="bases"):
        verify_element_rows([element], {Element}, {})
    with pytest.raises(ContractError, match="ids"):
        verify_element_rows([], set(), {})


def first_match(rules, row_id, kind=None):
    for index, rule in enumerate(rules):
        kinds = rule.get("kind")
        if kinds is not None and kind not in kinds:
            continue
        if fnmatch.fnmatchcase(row_id, rule["match"]):
            return index
    return None


def behave_match(rules, case):
    for index, rule in enumerate(rules):
        if not fnmatch.fnmatchcase(case["file"], rule["file"]):
            continue
        pattern = rule.get("scenario")
        if pattern is None or re.search(pattern, case["name"]):
            return index
    return None


def check_ownership(section, rules, rows, matcher):
    used = set()
    exact_claims = {}
    for rule in rules:
        if section != "behave" and not GLOB_CHARS & set(rule["match"]):
            exact_claims.setdefault(rule["match"], []).append(rule["task"])
    doubly = {k: v for k, v in exact_claims.items() if len(v) > 1}
    assert not doubly, f"{section}: rows claimed by more than one exact rule: {doubly}"
    for row in rows:
        assert isinstance(row["owner"], str) and TASK.match(row["owner"]), row["id"]
        index = matcher(row)
        if index is None:
            assert not row["owner_rule"].startswith(f"{section}["), row["id"]
            continue
        used.add(index)
        assert row["owner_rule"] == f"{section}[{index}]", row["id"]
        assert row["owner"] == rules[index]["task"], row["id"]
    dead = [rules[i] for i in range(len(rules)) if i not in used]
    assert not dead, f"{section}: rules that own no row: {dead}"


def test_every_row_one_owner():
    owners = load_toml("owners.toml")
    public = load_json("public.json")["rows"]
    oxml = load_json("oxml.json")["rows"]
    behave = load_json("behave.json")["cases"]
    tests = load_json("upstream-tests.json")["tests"]
    recipes = load_json("recipes.json")

    for name, rows in (("public", public), ("oxml", oxml)):
        ids = [r["id"] for r in rows]
        assert len(ids) == len(set(ids)), f"{name}: duplicate row ids"
        assert all(r["owner_rule"].startswith(f"{name}[") for r in rows), name
        check_ownership(
            name,
            owners[name],
            rows,
            lambda r, rules=owners[name]: first_match(rules, r["id"], r["kind"]),
        )
    check_ownership(
        "behave", owners["behave"], behave, lambda r: behave_match(owners["behave"], r)
    )

    by_id = {r["id"]: r for r in public + oxml}
    tests_rules = owners.get("tests", [])
    check_ownership(
        "tests", tests_rules, tests, lambda r: first_match(tests_rules, r["id"])
    )
    for test in tests:
        rule = test["owner_rule"]
        if rule.startswith("member:"):
            target = by_id[rule.removeprefix("member:")]
            assert test["owner"] == target["owner"], test["id"]
        elif rule.startswith("describe:"):
            target = by_id[rule.removeprefix("describe:")]
            assert test["owner"] == target["owner"], test["id"]
        elif rule.startswith(("public[", "oxml[")):
            section, index = rule.rstrip("]").split("[")
            fallback = owners[section][int(index)]
            assert fnmatch.fnmatchcase(test["owner_target"], fallback["match"]), test[
                "id"
            ]
            assert test["owner_target"] not in by_id, test["id"]
            assert test["owner"] == fallback["task"], test["id"]
        else:
            assert rule.startswith("tests["), test["id"]

    for item in recipes["recipes"] + recipes["allowlist"]:
        assert TASK.match(item["owner"]), item


def frozen_violations(baseline, current):
    """Baseline rows that vanished without an explicit, reasoned exclusion."""
    current_ids = {row["id"] for row in current["rows"]}
    excluded = current["excluded"]
    violations = []
    for row in baseline["rows"]:
        if row["id"] in current_ids:
            continue
        entry = excluded.get(row["id"])
        if (
            not entry
            or not entry["reason"].strip()
            or AUTOMATIC_EXCLUSION.match(entry["by"])
        ):
            violations.append(row["id"])
    return sorted(violations)


def frozen_baseline():
    rows = []
    for line in (
        (CONTRACTS / "baseline" / "public-ids.txt").read_text("utf-8").splitlines()
    ):
        if line and not line.startswith("#"):
            row_id, owner = line.split("\t")
            rows.append({"id": row_id, "owner": owner})
    return {"rows": rows}


def test_baseline_frozen_mechanism():
    row = {"id": "pptx.util.Length.inches"}
    baseline = {"rows": [row]}
    removed = {"rows": [], "excluded": {}}
    assert frozen_violations(baseline, removed) == [row["id"]]
    by_rule = {"reason": "dropped upstream", "by": "name[3]"}
    assert not frozen_violations(
        baseline, {"rows": [], "excluded": {row["id"]: by_rule}}
    )
    for automatic in ("fallback[2]", "annotation-only"):
        entry = {"reason": "private name", "by": automatic}
        excluded = {"rows": [], "excluded": {row["id"]: entry}}
        assert frozen_violations(baseline, excluded) == [row["id"]]


def test_baseline_frozen():
    baseline = frozen_baseline()
    assert len(baseline["rows"]) > 2000
    assert frozen_violations(baseline, load_json("public.json")) == []


def test_generation_reproducible():
    if sys.version_info[:2] != (3, 13):
        pytest.skip("ledgers are generated on CPython 3.13 only")
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_upstream_tests_all_classified():
    ledger = load_json("upstream-tests.json")
    rules = load_toml("upstream-test-rules.toml")["rule"]
    tests = ledger["tests"]
    ids = [t["id"] for t in tests]
    assert len(ids) == len(set(ids)) == ledger["count"] == 2700

    matched_rules = set()
    for test in tests:
        hits = [
            i
            for i, rule in enumerate(rules)
            if test["id"] == rule["match"]
            or test["id"].startswith(rule["match"] + "::")
            or test["id"].startswith(rule["match"] + "[")
        ]
        assert len(hits) == 1, f"{test['id']} matched rules {hits}"
        matched_rules.update(hits)
        rule = rules[hits[0]]
        assert DISPOSITION.match(rule["disposition"]), rule
        assert test["disposition"] == rule["disposition"], test["id"]
        assert test["placeholder"] == ("scn_pending_" in rule["disposition"]), test[
            "id"
        ]
    assert matched_rules == set(range(len(rules))), "rules that match no test id"
    assert ledger["meta"]["pending_placeholders"] == sum(
        t["placeholder"] for t in tests
    )


def test_run_unchanged_pass_on_python_pptx():
    tests = load_json("upstream-tests.json")["tests"]
    families = sorted(
        {t["id"].split("[")[0] for t in tests if t["disposition"] == "run-unchanged"}
    )
    args = load_json("upstream-tests.json")["meta"]["pytest_args"]
    options = [a for a in args if a not in ("--collect-only", "-q")]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-c", os.devnull, "--rootdir", str(REPO)]
        + options[:-1]
        + families,
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout[-3000:]


def test_owners_agree_with_exercised_rows():
    """Owners must agree with the rows a case's code touches (found by AST scan for
    upstream tests, by `Class.member` titles for behave), independently of how the
    owner was derived; a disagreement needs an owning rule with a `reason`."""
    owners = load_toml("owners.toml")
    rows = {r["id"]: r for r in load_json("public.json")["rows"]}
    rows.update({r["id"]: r for r in load_json("oxml.json")["rows"]})
    checked = 0
    cases = [("behave", c) for c in load_json("behave.json")["cases"]]
    cases += [("tests", t) for t in load_json("upstream-tests.json")["tests"]]
    for section, item in cases:
        exercised = item.get("exercises", [])
        checked += bool(exercised)
        row_owners = {rows[r]["owner"] for r in exercised}
        if section == "behave":
            agrees = row_owners <= {item["owner"]}
        else:
            agrees = not exercised or item["owner"] in row_owners
        if agrees:
            continue
        rule = item["owner_rule"]
        assert rule.startswith(f"{section}["), (item["id"], sorted(row_owners))
        index = int(rule[len(section) + 1 : -1])
        assert owners[section][index].get("reason"), (item["id"], sorted(row_owners))
    assert checked > 2000


def test_behave_count_973():
    ledger = load_json("behave.json")
    cases = ledger["cases"]
    assert ledger["definitions"] == 371
    assert len(cases) == ledger["count"] == 973
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert BEHAVE_ID.match(case["id"]), case["id"]
        assert case["id"].startswith(f"features/{case['file']}:"), case["id"]
        assert TASK.match(case["owner"]), case["id"]
    outlines = {c["id"].rsplit(":", 1)[0] for c in cases if c["id"].count(":") == 2}
    plain = {c["id"] for c in cases if c["id"].count(":") == 1}
    assert len(outlines | plain) == 371


SELF_HELPER_MODULE = """
from ..unitdata.shape import a_ph
from pptx.shapes.placeholder import BasePlaceholder


class DescribeBasePlaceholder:
    def it_knows_its_idx_value(self, idx_fixture):
        placeholder, idx = idx_fixture
        assert placeholder.idx == idx

    def idx_fixture(self):
        return BasePlaceholder(self.shape_elm_factory(), None), 1

    def shape_elm_factory(self):
        return helper()


def helper():
    return a_ph().element
"""


def test_xml_builders_behind_helpers_are_never_run_unchanged():
    sys.path.insert(0, str(REPO / "scripts"))
    from contracts_gen import test_rules

    tree = ast.parse(SELF_HELPER_MODULE)
    module_fx = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef))
    functions = test_rules.reachable(cls, cls.body[0], module_fx)
    assert {f.name for f in functions} >= {"idx_fixture", "shape_elm_factory", "helper"}
    classifier = test_rules.Classifier({"pptx.shapes.placeholder.BasePlaceholder"})
    imports = test_rules.imported_names(tree)
    assert classifier.classify(functions, imports) != test_rules.RUN_UNCHANGED

    families = (
        "shapes/test_placeholder.py::DescribeBasePlaceholder::it_knows_its_idx_value",
        "shapes/test_placeholder.py::DescribeBasePlaceholder::it_knows_its_placeholder_type",
    )
    for test in load_json("upstream-tests.json")["tests"]:
        if test["id"].removeprefix("tests/upstream_unit/src/").startswith(families):
            assert test["disposition"] != "run-unchanged", test["id"]


@pytest.mark.parametrize(
    ("rules", "fails"),
    [
        ([{"match": "pptx.chart.data*"}, {"match": "pptx.chart.datalabel*"}], True),
        ([{"match": "pptx.chart.data*", "prefix": True}], False),
        ([{"match": "pptx.chart.data.*"}, {"match": "pptx.chart.datalabel.*"}], False),
    ],
)
def test_a_trailing_star_after_a_name_cannot_swallow_a_sibling_module(rules, fails):
    sys.path.insert(0, str(REPO / "scripts"))
    from contracts_gen.common import ContractError, assign_owners

    rows = [
        {"id": "pptx.chart.data.ChartData"},
        {"id": "pptx.chart.datalabel.DataLabel"},
    ]
    rules = [{**rule, "task": "T25"} for rule in rules]
    if fails:
        with pytest.raises(ContractError, match="swallows a sibling id"):
            assign_owners("public", rules, rows)
    else:
        assign_owners("public", rules, rows)


def evidence_layout_problems(text):
    sys.path.insert(0, str(REPO / "scripts"))
    from contracts_gen.common import evidence_layout_problems as problems

    return problems(text)


def test_evidence_file_keeps_its_header_example_and_table():
    text = (CONTRACTS / "evidence.toml").read_text("utf-8")
    assert evidence_layout_problems(text) == []


def test_the_layout_check_sees_a_rewrite_that_split_on_the_commented_example():
    text = (CONTRACTS / "evidence.toml").read_text("utf-8")
    head, _, tail = text.partition("[evidence]\n")
    rows = sorted(line for line in tail.splitlines() if line.startswith('"pptx'))
    broken = head + "[evidence]\n" + "\n".join(rows) + "\n"
    problems = evidence_layout_problems(broken)
    assert problems and any("header" in p or "example" in p for p in problems)


def test_the_generator_refuses_an_evidence_file_a_rewrite_broke(tmp_path):
    sys.path.insert(0, str(REPO / "scripts"))
    from contracts_gen.common import ContractError, load_evidence

    assert load_evidence()
    text = (CONTRACTS / "evidence.toml").read_text("utf-8")
    head, _, tail = text.partition("\n[evidence]\n")
    broken = tmp_path / "evidence.toml"
    broken.write_text(head + "\n" + tail + "\n[evidence]\n")
    with pytest.raises(ContractError, match="contracts/evidence.toml"):
        load_evidence(broken)


def scenario_owners():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "oracle_owners", REPO / "tests" / "oracle" / "owners.py"
    )
    owners = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(owners)
    tables = owners.evidence_tables(REPO)
    return set(owners.declared_scenario_owners(REPO)) | {
        t[:3] for t, table in tables.items() if table.get("scenarios")
    }


def test_closed_set_invariant():
    closed = load_toml("closed-tasks.toml")["closed"]
    rows = load_json("public.json")["rows"]
    owners = {r["owner"] for r in rows} | scenario_owners()
    assert closed == sorted(set(closed)), "closed-tasks.toml: sorted, once each"
    assert set(closed) <= owners, sorted(set(closed) - owners)
    open_rows = sorted(
        r["id"] for r in rows if r["owner"] in closed and not r.get("evidence")
    )
    assert open_rows == [], f"a closed task owns rows without evidence: {open_rows[:5]}"


def declared_scenarios(path) -> list:
    """The names `@scenario` registers in a file, once per definition."""
    return [
        node.name
        for node in ast.parse(path.read_text("utf-8")).body
        if isinstance(node, ast.FunctionDef)
        and any(ast.unparse(d).split("(")[0] == "scenario" for d in node.decorator_list)
    ]


def python_test_exists(path, names) -> bool:
    """Whether `Class::...::test_function` names one test pytest collects from the file, each
    part directly inside the one before it. A parameter id does not resolve."""
    scope = ast.parse(path.read_text("utf-8")).body
    for depth, name in enumerate(names, 1):
        last = depth == len(names)
        kinds = (ast.FunctionDef, ast.AsyncFunctionDef) if last else ast.ClassDef
        found = [n for n in scope if isinstance(n, kinds) and n.name == name]
        prefixes = "test" if last else ("Test", "Describe")
        if len(found) != 1 or not name.startswith(prefixes):
            return False
        scope = found[0].body
    return True


def covered_by_resolver(root):
    """Whether an evidence id names, in full, one thing a lane runs: a scenario (a name one file
    registers once), a scenario file, a pytest node under tests/, a behave case of the ledger,
    or a test of rusty-pptx-core as `cargo test -- --list` prints it."""
    folder = root / "tests" / "oracle" / "scenarios"
    defined: dict = {}
    for path in sorted(folder.glob("test_*.py")):
        for name in declared_scenarios(path):
            defined[name] = defined.get(name, 0) + 1
    ledger = json.loads((root / "contracts" / "behave.json").read_text("utf-8"))
    behave = {case["id"] for case in ledger["cases"]}
    rust: list = []

    def resolves(ident):
        if ident.startswith("features/"):
            return ident in behave
        if ident.startswith("tests/"):
            file, *names = ident.split("::")
            path = root / file
            if not path.is_file() or not path.name.startswith("test_"):
                return False
            if not names:
                return path.parent == folder and bool(declared_scenarios(path))
            return python_test_exists(path, names)
        if "::" in ident:
            if not rust:
                rust.append(check_task.list_cargo_tests("rusty-pptx-core", cwd=root))
            return ident in rust[0]
        return defined.get(ident) == 1

    return resolves


def cited_ids() -> dict:
    """Every id one of the three ledgers gives as evidence, to a row that cites it."""
    cited = {}
    for name in ("public.json", "oxml.json"):
        for row in load_json(name)["rows"]:
            cited.update(dict.fromkeys(row.get("evidence", []), row["id"]))
    for test in load_json("upstream-tests.json")["tests"]:
        if test["disposition"].startswith("covered-by:"):
            ids = test["disposition"].removeprefix("covered-by:").split(",")
            cited.update(dict.fromkeys(ids, test["id"]))
    return cited


def test_every_cited_id_names_one_thing_that_runs():
    resolves = covered_by_resolver(REPO)
    cited = cited_ids()
    assert len(cited) > 800
    assert sorted(f"{i} ({row})" for i, row in cited.items() if not resolves(i)) == []


@pytest.mark.parametrize(
    "ident",
    [
        "scn_pending_opc_oxml",
        "scn_no_such_scenario",
        "tests/test_contracts.py::test_no_such_test",
        "tests/test_contracts.py::NoSuchClass::test_closed_set_invariant",
        "tests/test_contracts.py::test_every_cited_id_names_one_thing_that_runs[x]",
        "tests/test_contracts.py::covered_by_resolver",
        "tests/test_contracts.py",
        "tests/no_such_file.py",
        "opc::tests::no_such_function",
        "missing_module::tests::oxml_hand_members_match_the_fast_writers",
        "tests::oxml_hand_members_match_the_fast_writers",
        "features/act-action.feature:1",
    ],
)
def test_the_covered_by_check_sees_a_name_that_does_not_exist(ident):
    assert not covered_by_resolver(REPO)(ident)


def test_a_scenario_name_two_files_define_names_neither(tmp_path):
    scenarios = tmp_path / "tests" / "oracle" / "scenarios"
    scenarios.mkdir(parents=True)
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts" / "behave.json").write_text('{"cases": []}', "utf-8")
    body = "@scenario\ndef scn_twice(m, out):\n    pass\n"
    one = "@scenario\ndef scn_once(m, out):\n    pass\n\ndef scn_bare(m, out):\n    pass\n"
    (scenarios / "test_a.py").write_text(body + one, "utf-8")
    (scenarios / "test_b.py").write_text(body, "utf-8")
    resolves = covered_by_resolver(tmp_path)
    assert resolves("scn_once")
    assert not resolves("scn_twice") and not resolves("scn_bare")


def test_the_movie_and_video_cases_that_need_no_double_run_unchanged():
    # A whole-class review override once replaced them with scenarios (T24 review M2).
    video = "tests/upstream_unit/src/test_media.py::DescribeVideo::"
    movie = "tests/upstream_unit/src/shapes/test_picture.py::DescribeMovie::"
    eligible = [
        movie + "it_knows_its_shape_type",
        movie + "it_knows_its_media_type",
        video + "it_provides_access_to_the_video_bytestream",
        video + "it_knows_its_content_type",
        *(
            video + f"it_knows_an_extension_for_the_video[ext_fixture{n}]"
            for n in range(3)
        ),
        video + "it_knows_its_sha1_hash",
    ]
    ledger = load_json("upstream-tests.json")["tests"]
    found = {t["id"]: t["disposition"] for t in ledger if t["id"] in eligible}
    assert found == dict.fromkeys(eligible, "run-unchanged")


def test_t30b_411_the_oxml_ledger_is_checked_against_the_source_inventory():
    """OPC-11: tags, classes and xmlchemy declarations are read from the sdist's source as
    well, so a class or declaration both emission and validation missed fails generation."""
    import gen_contracts
    from contracts_gen import oxml as gen
    from contracts_gen.common import ContractError, upstream_source

    def build(**patched):
        owners = gen_contracts.load_toml("owners.toml")
        with upstream_source() as src:
            return gen.build_oxml(src, owners, {})

    build()
    real_registrations = gen.registrations
    real_descriptors = gen.descriptors

    def without_close():
        return {
            cls: tags
            for cls, tags in real_registrations().items()
            if cls.__name__ != "CT_Path2DClose"
        }

    def without_a_declaration():
        found = real_descriptors()
        for descriptors in found.values():
            if descriptors:
                descriptors.pop()
                break
        return found

    for name, filtered in (
        ("registrations", without_close),
        ("descriptors", without_a_declaration),
    ):
        original = getattr(gen, name)
        setattr(gen, name, filtered)
        try:
            with pytest.raises(ContractError, match="differ from the source"):
                build()
        finally:
            setattr(gen, name, original)
