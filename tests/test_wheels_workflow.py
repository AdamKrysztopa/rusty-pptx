""".github/workflows/wheels.yml agrees with the pins and the tests it stands on, and publishes
nothing. It runs only on demand, so no push shows a drift."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
MINORS = [f"3.{minor}" for minor in range(9, 16)]
PLATFORMS = {
    "macos-arm64": "macosx_11_0_arm64",
    "macos-x86_64": "macosx_10_12_x86_64",
    "manylinux-x86_64": "manylinux2014_x86_64.manylinux_2_17_x86_64",
    "manylinux-aarch64": "manylinux2014_aarch64.manylinux_2_17_aarch64",
    "musllinux-x86_64": "musllinux_1_2_x86_64",
    "musllinux-aarch64": "musllinux_1_2_aarch64",
    "windows-x86_64": "win_amd64",
    "windows-arm64": "win_arm64",
}


def read(path: str) -> str:
    return (REPO / path).read_text("utf-8")


def workflow() -> str:
    return read(".github/workflows/wheels.yml")


def jobs() -> dict[str, str]:
    body = workflow().split("\njobs:\n", 1)[1]
    parts = re.split(r"\n(?=  [\w-]+:\n)", "\n" + body)
    return {p.strip().split(":")[0]: p for p in parts if p.strip()}


def cells(job: str) -> dict[str, dict[str, str]]:
    """The `matrix.include` entries of a job, by name."""
    found = {}
    for block in re.split(r"\n          - ", jobs()[job])[1:]:
        block = block.split("\n    steps:")[0]
        pairs = dict(
            re.findall(
                r'^(?:            )?([\w-]+): "?([^"\n]*)"?$', block, re.MULTILINE
            )
        )
        found[pairs["name"]] = pairs
    return found


def test_it_runs_on_demand_with_a_read_only_token_and_publishes_nothing():
    text = workflow()
    assert re.search(r"^on:\n  workflow_dispatch:\n\n", text, re.MULTILINE), (
        "other triggers"
    )
    assert re.findall(r"^ *permissions:(.*(?:\n  .*)*)", text, re.MULTILINE) == [
        "\n  contents: read"
    ]
    for word in (
        "publish",
        "twine",
        "id-token",
        "secrets.",
        "command: upload",
        "pypi-token",
    ):
        assert word not in text.lower(), word


def test_every_job_the_release_needs_is_there():
    assert set(jobs()) == {
        "build",
        "sdist",
        "audit",
        "install",
        "sdist-offline",
        "free-threaded",
        "result",
    }


def test_one_wheel_is_built_for_each_platform():
    built = cells("build")
    assert {name: cell["tag"] for name, cell in built.items()} == PLATFORMS
    assert f"-eq {len(PLATFORMS)}" in jobs()["audit"]


def test_the_wheel_tags_are_the_ones_the_smoke_test_chooses_from():
    hosts = read("tests/dist/test_hosts.py")
    for tag in PLATFORMS.values():
        assert f'"{tag}"' in hosts, tag


def test_each_wheel_is_installed_on_every_minor_its_platform_has():
    installed = cells("install")
    assert set(installed) == set(PLATFORMS)
    for name, cell in installed.items():
        first = (
            2 if name == "windows-arm64" else 0
        )  # CPython for Windows on Arm starts at 3.11
        assert cell["pythons"].split() == MINORS[first:], name
    smokes = [
        s for s in jobs()["install"].split("\n      - ") if "install_smoke.py" in s
    ]
    assert len(smokes) == 2
    for step in smokes:
        assert '--sha256 "$sha"' in step and '--expect-python "$v"' in step, step


def test_the_maturin_and_rust_pins_are_the_repository_s():
    (maturin,) = re.findall(r'"maturin==([\d.]+)"', read("pyproject.toml"))
    text = workflow()
    assert f"MATURIN_VERSION: v{maturin}\n" in text
    assert re.findall(r"maturin==([\d.]+)", text) == [maturin]
    (channel,) = re.findall(
        r'^channel = "([\d.]+)"', read("rust-toolchain.toml"), re.MULTILINE
    )
    pinned = re.findall(r'^          toolchain: "([\d.]+)"', text, re.MULTILINE)
    assert pinned and set(pinned) == {channel}


def test_actions_from_outside_github_and_the_repository_s_own_are_pinned_to_a_commit():
    ours = re.findall(r"uses: (\S+)@", read(".github/workflows/ci.yml"))
    for action, ref in re.findall(r"uses: (\S+)@(\S+)", workflow()):
        if action not in ours and not action.startswith("actions/"):
            assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{action}@{ref}"


@pytest.mark.parametrize("job", ["sdist-offline", "free-threaded"])
def test_the_sdist_jobs_start_from_the_artifact(job):
    body = jobs()[job]
    assert "needs: sdist" in body and "actions/download-artifact@" in body


def test_the_offline_build_precedes_the_checkout_and_has_no_network():
    body = jobs()["sdist-offline"]
    assert body.index("unshare --net") < body.index("actions/checkout@")
    assert "--no-index" in body and "CARGO_NET_OFFLINE=true" in body


def test_the_refusal_the_workflow_expects_is_the_build_script_s():
    (message,) = re.findall(
        r'cargo::error=([^"]+)"', read("crates/rusty-pptx-py/build.rs")
    )
    assert f'grep -F "{message}" install.log' in jobs()["free-threaded"]


def step(job: str, name: str) -> str:
    (found,) = [
        s for s in jobs()[job].split("\n      - ") if f"name: {name}\n" in s + "\n"
    ]
    return found


def script(job: str, name: str) -> str:
    """The `run:` block of a step, dedented."""
    body = step(job, name).split("        run: |\n", 1)[1]
    lines = []
    for line in body.split("\n"):
        if line.strip() and not line.startswith("          "):
            break
        lines.append(line[10:])
    return "\n".join(lines) + "\n"


def run_bash(source: str, cwd: pathlib.Path, **env: str):
    bash = shutil.which("bash")
    assert bash
    shims = cwd / "shims"
    shims.mkdir(exist_ok=True)
    for name in ("python", "python3"):
        if not (shims / name).exists():
            (shims / name).symlink_to(sys.executable)
    environ = {**os.environ, "PATH": f"{shims}{os.pathsep}{os.environ['PATH']}", **env}
    return subprocess.run(
        [bash, "-e", "-o", "pipefail", "-c", source],
        cwd=cwd,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
    )


TAG_STEP = "one wheel with the expected tag, and its hash"


def wheel_name(tag: str, version: str = "0.1.0", python: str = "cp39-abi3") -> str:
    return f"rusty_pptx-{version}-{python}-{tag}.whl"


def tag_check(tmp_path, tag: str, present: list[str]):
    dist = tmp_path / "dist"
    dist.mkdir()
    for name in present:
        (dist / name).write_bytes(b"wheel " + name.encode())
    source = script("build", TAG_STEP).replace("${{ matrix.tag }}", tag)
    return run_bash(source, tmp_path)


@pytest.mark.parametrize("name, tag", PLATFORMS.items())
def test_the_tag_check_takes_the_wheel_maturin_names_for_the_platform(
    tmp_path, name, tag
):
    done = tag_check(tmp_path, tag, [wheel_name(tag)])
    assert done.returncode == 0, done.stderr
    kept = tmp_path / "out" / wheel_name(tag)
    digest = hashlib.sha256(kept.read_bytes()).hexdigest()
    assert (tmp_path / "out" / f"{wheel_name(tag)}.sha256").read_text() == digest


@pytest.mark.parametrize(
    "cell, present",
    [
        pytest.param(
            "manylinux-x86_64",
            ["manylinux_2_17_x86_64.manylinux2014_x86_64"],
            id="the tags in the other order",
        ),
        pytest.param(
            "manylinux-x86_64",
            ["manylinux2014_x86_64"],
            id="one of the two tags",
        ),
        pytest.param(
            "manylinux-aarch64",
            ["manylinux2014_x86_64.manylinux_2_17_x86_64"],
            id="another architecture",
        ),
        pytest.param(
            "musllinux-x86_64",
            ["manylinux2014_x86_64.manylinux_2_17_x86_64"],
            id="a glibc wheel for a musl cell",
        ),
        pytest.param(
            "macos-arm64", ["macosx_11_0_x86_64"], id="the wrong macOS architecture"
        ),
        pytest.param("windows-x86_64", ["win_arm64"], id="the wrong Windows one"),
        pytest.param("windows-x86_64", [], id="no wheel"),
    ],
)
def test_the_tag_check_refuses_a_wheel_the_platform_does_not_need(
    tmp_path, cell, present
):
    tag = PLATFORMS[cell]
    done = tag_check(tmp_path, tag, [wheel_name(t) for t in present])
    assert done.returncode != 0


@pytest.mark.parametrize(
    "variant",
    [
        wheel_name("{tag}", python="cp310-abi3"),
        wheel_name("{tag}", python="cp39-none"),
        "rusty_pptx-0.1.0-extra-cp39-abi3-{tag}.whl",
        "other-0.1.0-cp39-abi3-{tag}.whl",
        "rusty_pptx-0.1.0-cp39-abi3-{tag}.whl.sha256",
        "rusty_pptx-0.1.0-cp39-abi3-x{tag}.whl",
    ],
)
def test_the_tag_check_is_not_a_loose_match(tmp_path, variant):
    tag = PLATFORMS["manylinux-x86_64"]
    assert tag_check(tmp_path, tag, [variant.format(tag=tag)]).returncode != 0


def test_the_tag_check_refuses_a_second_wheel(tmp_path):
    tag = PLATFORMS["manylinux-x86_64"]
    present = [wheel_name(tag), wheel_name("win_amd64")]
    assert tag_check(tmp_path, tag, present).returncode != 0


STAND_IN = ".github/musl-static-libgcc"


def maturin_step() -> str:
    (found,) = [
        s for s in jobs()["build"].split("\n      - ") if "PyO3/maturin-action" in s
    ]
    return found


def test_no_wheel_bundles_a_library():
    text = workflow()
    assert "--auditwheel check" in maturin_step()
    for word in ("repair", "patchelf", "--auditwheel skip"):
        assert word not in text, word


def test_every_linux_build_can_read_the_checkout_for_its_source_hash():
    step = maturin_step()
    assert 'git config --global --add safe.directory "$GITHUB_WORKSPACE"' in step
    assert 'git -C "$GITHUB_WORKSPACE" rev-parse HEAD' in step


def test_a_windows_checkout_keeps_the_line_endings_of_the_package():
    attributes = subprocess.run(
        ["git", "check-attr", "eol", "--", "python/rusty_pptx/__init__.py"],
        cwd=REPO,
        check=True,
        capture_output=True,
        text=True,
    )
    assert attributes.stdout.endswith("eol: lf\n")


def test_only_the_musllinux_extensions_link_the_gcc_runtime_statically():
    flagged = {name for name, cell in cells("build").items() if cell.get("static_gcc")}
    assert flagged == {"musllinux-x86_64", "musllinux-aarch64"}
    (before,) = re.findall(
        r"^ +(\$\{\{ matrix\.static_gcc .+)$", maturin_step(), re.MULTILINE
    )
    assert f"-L native=$GITHUB_WORKSPACE/{STAND_IN}" in before
    assert "--exclude-libs=libgcc_eh.a:libgcc.a" in before
    assert before.endswith("|| '' }}")
    assert workflow().count("RUSTFLAGS") == 1, "no other job or cell sets rustflags"


def test_the_stand_in_for_libgcc_s_takes_the_static_runtime():
    script = read(f"{STAND_IN}/libgcc_s.so")
    body = re.sub(r"/\*.*?\*/", "", script, flags=re.DOTALL)
    assert body.split() == ["GROUP", "(", "-lgcc_eh", "-lgcc", ")"]
    assert sorted(p.name for p in (REPO / STAND_IN).iterdir()) == ["libgcc_s.so"]


def test_git_keeps_the_stand_in():
    ignored = subprocess.run(
        ["git", "-C", str(REPO), "check-ignore", "-q", f"{STAND_IN}/libgcc_s.so"],
        check=False,
    )
    assert ignored.returncode == 1, ".gitignore (*.so) hides the linker script"


def test_the_offline_build_runs_with_the_runner_s_home():
    build = script("sdist-offline", "build with the network off")
    sudo = [line for line in build.split("\n") if "preserve-env" in line]
    assert len(sudo) == 1 and '"HOME=$HOME"' in sudo[0], sudo


def test_every_job_that_can_still_say_something_runs_after_a_failed_build():
    for job in ("audit", "install"):
        assert "\n    if: ${{ !cancelled() }}\n" in jobs()[job], job
    for job in ("build", "sdist", "sdist-offline", "free-threaded"):
        assert "\n    if:" not in jobs()[job], job


def test_the_audit_steps_each_run_on_what_is_there():
    audit = jobs()["audit"]
    steps = audit.split("\n      - ")
    named = [s for s in steps if "name:" in s and "run:" in s]
    assert len(named) >= 3
    for s in named:
        assert "        if: ${{ !cancelled() }}\n" in s, s.split("\n")[0]


def test_an_install_job_does_not_wait_for_another_platform_s_build():
    install = jobs()["install"]
    download = step("install", "this platform's wheel, absent when its build failed")
    assert "name: wheel-${{ matrix.name }}" in download
    assert "needs: build" in install


RESULT = "every job succeeded"


def test_the_run_is_red_unless_every_job_succeeded():
    result = jobs()["result"]
    others = set(jobs()) - {"result"}
    (needs,) = re.findall(r"^    needs: \[([^\]]+)\]$", result, re.MULTILINE)
    assert set(re.split(r",\s*", needs)) == others
    assert "\n    if: ${{ always() }}\n" in result
    assert "NEEDS: ${{ toJSON(needs) }}" in result


@pytest.mark.parametrize(
    "outcomes, passes",
    [
        ({"build": "success", "sdist": "success"}, True),
        ({"build": "success", "sdist": "skipped"}, False),
        ({"build": "failure", "sdist": "success"}, False),
        ({"build": "success", "sdist": "cancelled"}, False),
        ({}, False),
    ],
)
def test_the_result_step_passes_only_when_every_job_did(tmp_path, outcomes, passes):
    needs = {
        name: {"result": result, "outputs": {}} for name, result in outcomes.items()
    }
    done = run_bash(script("result", RESULT), tmp_path, NEEDS=json.dumps(needs))
    assert (done.returncode == 0) is passes, done.stdout + done.stderr
    for name, result in outcomes.items():
        assert f"{name}: {result}" in done.stdout


def test_the_audit_directory_exists_even_when_the_wheel_count_is_wrong(tmp_path):
    (tmp_path / "dist").mkdir()
    source = script("audit", "every platform's wheel and the sdist, as built")
    done = run_bash(source, tmp_path)
    assert done.returncode != 0
    assert (tmp_path / "audit").is_dir(), "the steps after it write into audit/"
