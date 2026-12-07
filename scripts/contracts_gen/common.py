from __future__ import annotations

import enum
import fnmatch
import hashlib
import importlib.util
import inspect
import json
import pathlib
import re
import sys
import tarfile
import tempfile
from contextlib import contextmanager

try:
    import tomllib
except ModuleNotFoundError:
    import tomli as tomllib

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
CONTRACTS = REPO / "contracts"
TASK = re.compile(r"^T(09|1[0-9]|2[0-9]|30)$")
# A lone trailing star straight after a name character: `pptx.chart.data*` also matches
# `pptx.chart.datalabel`, so such a rule may only own its own id and ids below it.
NAME_STAR = re.compile(r"^[^*?\[]*\w\*$")


class ContractError(Exception):
    pass


def load_toml(name: str) -> dict:
    with open(CONTRACTS / name, "rb") as f:
        return tomllib.load(f)


def evidence_layout_problems(text: str) -> list[str]:
    """What a scripted rewrite of contracts/evidence.toml drops when it splits on a substring
    the commented example in the header also contains."""
    lines = text.splitlines()
    problems = []
    if not lines or not lines[0].startswith("# Executable evidence"):
        problems.append("the header comment is gone")
    if not any(line.startswith('# "pptx.') for line in lines):
        problems.append("the commented example row is gone")
    if lines.count("[evidence]") != 1:
        problems.append("the [evidence] table header is not a line of its own, once")
    entries = [line for line in lines if line.startswith('"pptx')]
    table = tomllib.loads(text).get("evidence", {})
    if len(table) != len(entries):
        problems.append(f"{len(entries)} entry lines but {len(table)} table keys")
    return problems


def load_evidence(path: pathlib.Path | None = None) -> dict:
    """contracts/evidence.toml's table; a layout a scripted edit broke is an error, not an
    empty merge."""
    text = (path or CONTRACTS / "evidence.toml").read_text("utf-8")
    problems = evidence_layout_problems(text)
    if problems:
        raise ContractError("contracts/evidence.toml: " + "; ".join(problems))
    return tomllib.loads(text).get("evidence", {})


def dump_json(obj) -> str:
    return json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def short_hash(text: str | None) -> str | None:
    if not text:
        return None
    return hashlib.sha256(inspect.cleandoc(text).encode()).hexdigest()[:16]


def vendor_module():
    path = REPO / "scripts" / "vendor_upstream.py"
    spec = importlib.util.spec_from_file_location("vendor_upstream", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("vendor_upstream", module)
    spec.loader.exec_module(module)
    return module


@contextmanager
def upstream_source():
    """Yield the `src/` directory of the pinned, sha256-verified python-pptx sdist."""
    vendor = vendor_module()
    archive = vendor.fetch(
        vendor.Download("python-pptx sdist", vendor.SDIST_URL, vendor.SDIST_SHA256)
    )
    prefix = f"{vendor.SDIST_ROOT}/src/pptx/"
    with tarfile.open(archive) as tar:
        members = sorted(
            m.name for m in tar.getmembers() if m.isfile() and m.name.startswith(prefix)
        )
    with tempfile.TemporaryDirectory(prefix="contracts-") as scratch:
        vendor.unpack(archive, pathlib.Path(scratch), members)
        src = pathlib.Path(scratch) / vendor.SDIST_ROOT / "src"
        check_installed_matches(src)
        yield src


def check_installed_matches(src: pathlib.Path) -> None:
    import pptx

    if pptx.__version__ != "1.0.2":
        raise ContractError(f"python-pptx {pptx.__version__} installed, need 1.0.2")
    installed = pathlib.Path(pptx.__file__).parent
    for path in sorted((src / "pptx").rglob("*.py")):
        rel = path.relative_to(src / "pptx")
        live = installed / rel
        if not live.is_file() or live.read_bytes() != path.read_bytes():
            raise ContractError(f"installed pptx/{rel} differs from the pinned sdist")


def jsonable(value):
    if value is inspect.Parameter.empty:
        return {"empty": True}
    if isinstance(value, enum.Enum):
        cls = type(value)
        return {"enum": f"{cls.__module__}.{cls.__qualname__}", "member": value.name}
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        if type(value) is int:
            return value
        cls = type(value)
        return {"type": f"{cls.__module__}.{cls.__qualname__}", "int": int(value)}
    if isinstance(value, float):
        return {"float": repr(value)}
    if isinstance(value, (tuple, list, frozenset, set)):
        items = [jsonable(v) for v in value]
        if isinstance(value, (frozenset, set)):
            items = sorted(items, key=dump_json)
        return {type(value).__name__: items}
    if isinstance(value, bytes):
        return {"bytes_sha256": hashlib.sha256(value).hexdigest(), "len": len(value)}
    if isinstance(value, dict):
        pairs = [[jsonable(k), jsonable(v)] for k, v in value.items()]
        return {"dict": sorted(pairs, key=dump_json)}
    if isinstance(value, type):
        return {"class": f"{value.__module__}.{value.__qualname__}"}
    return {"repr": re.sub(r" at 0x[0-9a-f]+", "", repr(value))}


def glob_first(rules: list[dict], row_id: str, kind: str | None = None):
    for index, rule in enumerate(rules):
        kinds = rule.get("kind")
        if kinds is not None and kind not in kinds:
            continue
        if fnmatch.fnmatchcase(row_id, rule["match"]):
            return index
    return None


def assign_owners(section: str, rules: list[dict], rows: list[dict]) -> None:
    """Give every row the task of the first matching rule; fail on unowned rows or dead rules."""
    for rule in rules:
        if not TASK.match(rule["task"]):
            raise ContractError(f"owners.toml [{section}] bad task {rule}")
    used: set[int] = set()
    unowned = []
    siblings = []
    for row in rows:
        index = glob_first(rules, row["id"], row.get("kind"))
        if index is None:
            unowned.append(row["id"])
            continue
        used.add(index)
        pattern = rules[index]["match"]
        if (
            NAME_STAR.match(pattern)
            and not rules[index].get("prefix")
            and row["id"][len(pattern) - 1 :][:1] not in ("", ".")
        ):
            siblings.append(f"{section}[{index}] {pattern!r} owns {row['id']}")
        row["owner"] = rules[index]["task"]
        row["owner_rule"] = f"{section}[{index}]"
    if unowned:
        listing = "\n  ".join(unowned[:40])
        raise ContractError(f"{len(unowned)} unowned {section} rows:\n  {listing}")
    if siblings:
        raise ContractError(
            "owners.toml rules whose trailing star swallows a sibling id "
            "(write `id` plus `id.*`, or mark a deliberate prefix `prefix = true`):\n  "
            + "\n  ".join(siblings[:40])
        )
    dead = [f"{section}[{i}] {rules[i]}" for i in range(len(rules)) if i not in used]
    if dead:
        raise ContractError(
            "owners.toml rules that own no row:\n  " + "\n  ".join(dead)
        )
