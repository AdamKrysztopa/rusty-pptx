"""Repository properties no single edit shows: caches, hook-written files, tracked state."""

from __future__ import annotations

import json
import pathlib
import re
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import oracle_envs


def test_wheel_installs_bypass_the_uv_cache(monkeypatch, tmp_path):
    wheel = tmp_path / "rusty_pptx-0-py3-none-any.whl"
    wheel.touch()
    calls = []
    monkeypatch.setattr(oracle_envs, "run", lambda *cmd: calls.append(list(cmd)))
    monkeypatch.setattr(oracle_envs, "newest_wheel", lambda: wheel)
    monkeypatch.setattr(oracle_envs, "make_venv", lambda venv: venv / "bin" / "python")
    oracle_envs.candidate(build=False)
    oracle_envs.dev()
    installs = [c for c in calls if c[:3] == ["uv", "pip", "install"]]
    assert len(installs) == 2
    for call in installs:
        assert "--no-cache" in call, (
            f"{call} would leave an unpacked wheel in ~/.cache/uv"
        )


def test_the_mini_font_generator_refuses_to_overwrite_the_committed_fonts():
    done = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "make_mini_fonts.py"), "--all"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode != 0 and "--out" in done.stderr
    status = subprocess.run(
        ["git", "status", "--porcelain", "tests/corpus"],
        cwd=REPO,
        capture_output=True,
        text=True,
        check=True,
    )
    assert status.stdout == ""


def ci_jobs() -> dict[str, str]:
    jobs: dict[str, list[str]] = {}
    current = None
    inside = False
    for line in (
        (REPO / ".github" / "workflows" / "ci.yml").read_text("utf-8").splitlines()
    ):
        if line == "jobs:":
            inside = True
        elif inside and re.match(r"^  [\w-]+:$", line):
            current = line.strip()[:-1]
            jobs[current] = []
        elif inside and current:
            jobs[current].append(line)
    return {name: "\n".join(lines) for name, lines in jobs.items()}


def test_every_ci_job_that_runs_a_test_lane_installs_the_wheel_first():
    missing = [
        name
        for name, body in ci_jobs().items()
        if "scripts/test.py" in body and not re.search(r"maturin (build|develop)", body)
    ]
    assert not missing, f"{missing} import rusty_pptx without building it"


@pytest.mark.parametrize(
    ("version", "recreated"),
    [(f"{oracle_envs.PYTHON}.1", False), ("3.2.1", True), (None, True)],
)
def test_an_environment_of_the_same_interpreter_survives_a_failed_install(
    monkeypatch, tmp_path, version, recreated
):
    venv = tmp_path / ".venv-oracle"
    if version:
        python = oracle_envs.venv_python(venv)
        python.parent.mkdir(parents=True)
        python.touch()
        (venv / "pyvenv.cfg").write_text(f"home = x\nversion_info = {version}\n")
    calls = []
    monkeypatch.setattr(oracle_envs, "run", lambda *cmd: calls.append(list(cmd)))
    oracle_envs.make_venv(venv)
    assert any("--clear" in call for call in calls) == recreated


@pytest.mark.parametrize(("module", "status"), [("pptx", 1), ("rusty_pptx", 0)])
def test_a_sentinel_row_the_oracle_cannot_run_fails(monkeypatch, module, status):
    monkeypatch.syspath_prepend(str(REPO / "bench"))
    import kit_sentinels

    monkeypatch.setattr(kit_sentinels, "run", lambda name: {"a": "missing", "b": 1.0})
    assert kit_sentinels.main(["--module", module]) == status


def test_t13h_reports_the_call_counts_used_for_its_sentinels(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(REPO))
    from bench import t13h_rows

    protocol = t13h_rows.protocol
    monkeypatch.setattr(t13h_rows, "build", lambda _module: {})
    monkeypatch.setattr(t13h_rows.os, "getloadavg", lambda: (0, 0, 0), raising=False)
    monkeypatch.setattr(
        protocol, "measure", lambda _call, _env, calls=protocol.CALLS: calls
    )

    output = tmp_path / "rows.json"
    assert t13h_rows.main(["--json", str(output)]) == 0
    rows = json.loads(output.read_text("utf-8"))
    meta = rows.pop("_meta")
    overrides_used = {
        name: calls for name, calls in rows.items() if calls != protocol.CALLS
    }
    assert overrides_used
    assert meta.get("calls_override") == overrides_used


@pytest.mark.parametrize("workflow", ["ci.yml", "nightly.yml"])
def test_ci_runs_the_large_memory_case_the_local_ceiling_keeps_out(workflow):
    text = (REPO / ".github" / "workflows" / workflow).read_text("utf-8")
    steps = re.split(r"\n      - ", text)
    hooks = [s for s in steps if "scripts/test.py hooks" in s]
    assert hooks
    for step in hooks:
        assert 'RUSTY_PPTX_LARGE_MEMORY: "1"' in step, step
        assert 'RUSTY_PPTX_MEMORY_MB: "6144"' in step, step


def workflow_jobs(name: str) -> dict[str, list[str]]:
    """Each job of a workflow as the text of its header and of each step."""
    text = (REPO / ".github" / "workflows" / name).read_text("utf-8")
    body = text.split("\njobs:\n", 1)[1]
    jobs = re.split(r"\n(?=  [\w-]+:\n)", "\n" + body)
    return {
        job.strip().split(":")[0]: re.split(r"\n(?=      - )", job)
        for job in jobs
        if job.strip()
    }


@pytest.mark.parametrize(
    "workflow", sorted(p.name for p in (REPO / ".github" / "workflows").glob("*.yml"))
)
def test_every_job_has_a_wall_clock(workflow):
    # GitHub's own ceiling is 360 minutes: a hung job holds a runner that long.
    jobs = workflow_jobs(workflow)
    assert jobs
    unbounded = []
    for name, (header, *_) in jobs.items():
        found = re.search(r"^    timeout-minutes: (\d+)$", header, re.MULTILINE)
        if not found or not 0 < int(found[1]) <= 180:
            unbounded.append(name)
    assert not unbounded, unbounded


@pytest.mark.parametrize(
    "job", ["stateful", "fuzz", "threads-churn", "corpus", "mutants"]
)
def test_every_build_of_a_harness_job_has_a_wall_clock(job):
    header, *steps = workflow_jobs("nightly.yml")[job]
    assert re.search(r"^    timeout-minutes: \d+$", header, re.MULTILINE), job
    builds = [s for s in steps if re.search(r"maturin|cargo|rustup|uv sync|run\.py", s)]
    assert builds, job
    for step in builds:
        assert re.search(r"^        timeout-minutes: \d+$", step, re.MULTILINE), step


def test_the_corpus_runner_and_its_acceptance_step_have_their_own_wall_clock():
    _header, *steps = workflow_jobs("nightly.yml")["corpus"]
    (run,) = [s for s in steps if "tests.corpus_mutation.runner" in s]
    assert re.search(r"^        timeout-minutes: \d+$", run, re.MULTILINE), run
    assert "tests.corpus_mutation.outcomes" in run
    assert "--require-clean" in run
    assert "scripts/oracle_envs.py" in "\n".join(steps)


def test_the_mutants_job_runs_the_listed_files_and_is_bounded():
    _header, *steps = workflow_jobs("nightly.yml")["mutants"]
    (run,) = [s for s in steps if "cargo mutants" in s]
    assert re.search(r"^        timeout-minutes: \d+$", run, re.MULTILINE), run
    assert "--lib" in run and "--file" in run


CEILING_SETTING = r"(RUSTY_PPTX_(?:MEMORY_MB|LARGE_MEMORY))\s*[:=]"


@pytest.mark.parametrize("workflow", ["ci.yml", "nightly.yml"])
def test_only_the_large_memory_step_raises_the_ceiling(workflow):
    text = (REPO / ".github" / "workflows" / workflow).read_text("utf-8")
    steps = [s for _, *steps in workflow_jobs(workflow).values() for s in steps]
    (large,) = [s for s in steps if "scripts/test.py hooks" in s]
    assert 'RUSTY_PPTX_LARGE_MEMORY: "1"' in large, large
    assert 'RUSTY_PPTX_MEMORY_MB: "6144"' in large, large
    assert sorted(re.findall(CEILING_SETTING, text)) == [
        "RUSTY_PPTX_LARGE_MEMORY",
        "RUSTY_PPTX_MEMORY_MB",
    ], "set outside the large-memory step"


@pytest.mark.parametrize("workflow", ["ci.yml", "nightly.yml", "wheels.yml"])
def test_no_job_or_step_repeats_its_env_key(workflow):
    for header, *steps in workflow_jobs(workflow).values():
        assert len(re.findall(r"^    env:", header, re.MULTILINE)) <= 1, header
        for step in steps:
            assert len(re.findall(r"^        env:", step, re.MULTILINE)) <= 1, step
