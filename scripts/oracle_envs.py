"""Create the two isolated interpreters the differential harness runs against.

    uv run python scripts/oracle_envs.py --build            # both, building the wheel first
    uv run python scripts/oracle_envs.py candidate          # reinstall the newest dist/*.whl
    uv run python scripts/oracle_envs.py candidate --build  # maturin build into dist/, then install
    uv run python scripts/oracle_envs.py dev                # the newest dist/*.whl over the running env

.venv-oracle: python-pptx 1.0.2 and its runtime dependencies at the versions uv.lock resolved
for the dev group (read from the running interpreter), and nothing else.
.venv-candidate: the newest rusty_pptx wheel in dist/ (CI puts its wheel there) and nothing else.
"""

from __future__ import annotations

import importlib.metadata as md
import os
import pathlib
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
ORACLE_VENV = REPO / ".venv-oracle"
CANDIDATE_VENV = REPO / ".venv-candidate"
DIST = REPO / "dist"
ORACLE_DISTS = ("python-pptx", "lxml", "Pillow", "XlsxWriter", "typing-extensions")
PYTHON = f"{sys.version_info.major}.{sys.version_info.minor}"


def foreign_target_dir(
    repo: pathlib.Path = REPO, env: dict[str, str] | None = None
) -> str | None:
    """A CARGO_TARGET_DIR outside `repo`, or None. Cargo hashes the workspace's path crates
    relative to the workspace root, so two worktrees sharing a target dir build each other's
    stale artifacts."""
    target = (env if env is not None else os.environ).get("CARGO_TARGET_DIR")
    if not target:
        return None
    resolved = (repo / target).resolve()
    if resolved == repo.resolve() or repo.resolve() in resolved.parents:
        return None
    return str(resolved)


def refuse_foreign_target_dir(
    repo: pathlib.Path = REPO, env: dict[str, str] | None = None
) -> None:
    target = foreign_target_dir(repo, env)
    if target:
        raise SystemExit(
            f"refusing to build: CARGO_TARGET_DIR={target} is outside {repo}; another "
            "worktree's sources would be built into it. Unset it, or give this worktree "
            "its own target dir inside it."
        )


def run(
    *cmd: str | pathlib.Path,
    cwd: pathlib.Path = REPO,
    env: dict[str, str] | None = None,
) -> None:
    print("+", " ".join(map(str, cmd)), flush=True)
    subprocess.run(
        [str(c) for c in cmd],
        check=True,
        cwd=cwd,
        env=env,
    )


SNAPSHOT = REPO / "target" / "oracle-snapshot"
# Nothing the extension is built from lives here.
NOT_BUILT = (
    "tests/",
    "bench/",
    "docs/",
    "fuzz/",
    "tools/",
    "features/",
    "features-overlay/",
)


def snapshot_env(repo: pathlib.Path) -> dict[str, str]:
    """Keep the caller's environment without Git's repository and index overrides."""
    local_vars = subprocess.check_output(
        ["git", "rev-parse", "--local-env-vars"], cwd=repo, text=True
    )
    env = os.environ.copy()
    for name in local_vars.splitlines():
        env.pop(name, None)
    return env


def snapshot(
    repo: pathlib.Path = REPO,
    dest: pathlib.Path = SNAPSHOT,
    *,
    env: dict[str, str] | None = None,
) -> pathlib.Path:
    """Copy what the build reads into `dest`, a git checkout of its own, so the compiler and
    the build script's fingerprint read the same frozen files: an edit made while the build
    runs, and reverted before it ends, reaches neither."""
    listed = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others"]
        + ["--exclude-standard"],
        check=True,
        capture_output=True,
    ).stdout.split(b"\0")
    wanted = sorted(
        {name.decode() for name in listed if name} - {""},
    )
    wanted = [n for n in wanted if not n.startswith(NOT_BUILT)]
    if env is None:
        env = snapshot_env(repo)
    if dest.exists():
        shutil.rmtree(dest / "src-tree", ignore_errors=True)
    tree = dest / "src-tree"
    for name in wanted:
        source = repo / name
        if not source.is_file():
            continue
        target = tree / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    if not (tree / ".git").exists():
        subprocess.run(["git", "init", "-q", str(tree)], check=True, env=env)
    if wanted:
        # The fingerprint reads file contents from the working tree and names from Git.
        # Seed those names explicitly so force-added ignored files and tracked deletions
        # have the same membership in the snapshot. No index blob supplies build contents.
        blob = subprocess.check_output(
            ["git", "hash-object", "-w", "--stdin"], input=b"", cwd=tree, env=env
        ).strip()
        entries = b"".join(
            b"100644 " + blob + b"\t" + os.fsencode(name) + b"\0" for name in wanted
        )
        subprocess.run(
            ["git", "update-index", "-z", "--index-info"],
            input=entries,
            cwd=tree,
            check=True,
            env=env,
        )
    return tree


def venv_python(venv: pathlib.Path) -> pathlib.Path:
    return venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def interpreter_of(venv: pathlib.Path) -> str | None:
    """`major.minor` of the environment at `venv`, None when there is none."""
    config = venv / "pyvenv.cfg"
    if not config.is_file() or not venv_python(venv).exists():
        return None
    for line in config.read_text("utf-8").splitlines():
        key, _, value = line.partition("=")
        if key.strip() == "version_info":
            return ".".join(value.strip().split(".")[:2])
    return None


def make_venv(venv: pathlib.Path) -> pathlib.Path:
    """Recreate only for another interpreter, so an install that fails (no network) leaves
    the packages of the last one instead of an empty environment."""
    if interpreter_of(venv) != PYTHON:
        run("uv", "venv", "--clear", "--python", PYTHON, venv)
    return venv_python(venv)


def assert_no_olefile(
    python: pathlib.Path | str, *, extra_pythonpath: str | None = None
) -> None:
    """Assert optional `olefile` is absent so Pillow OLE image plugins cannot vary by env."""
    env = dict(os.environ)
    cmd = [str(python)]
    if extra_pythonpath is not None:
        env["PYTHONPATH"] = extra_pythonpath
    else:
        cmd.append("-I")
    cmd += [
        "-c",
        "import importlib.util, sys; sys.exit(1 if importlib.util.find_spec('olefile') is not None else 0)",
    ]
    proc = subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise SystemExit(
            f"refusing oracle env: optional dependency 'olefile' is importable in {python}; "
            "Pillow OLE plugins must stay absent for deterministic image parity"
        )


def oracle() -> None:
    pins = [f"{name}=={md.version(name)}" for name in ORACLE_DISTS]
    if md.version("python-pptx") != "1.0.2":
        raise SystemExit(
            "run under `uv run`: the dev environment must pin python-pptx 1.0.2"
        )
    python = make_venv(ORACLE_VENV)
    run("uv", "pip", "install", "--python", python, *pins)
    assert_no_olefile(python)


def newest_wheel() -> pathlib.Path:
    wheels = sorted(DIST.glob("rusty_pptx-*.whl"), key=lambda p: p.stat().st_mtime)
    if not wheels:
        raise SystemExit(f"no rusty_pptx wheel in {DIST}; pass --build")
    return wheels[-1]


def install_wheel(python: pathlib.Path | str, wheel: pathlib.Path) -> None:
    """A local wheel is unpacked into uv's cache on every install and never evicted, so
    each rebuild would leave a full copy (113 GB once); `--no-cache` skips that."""
    run(
        "uv",
        "pip",
        "install",
        "--no-cache",
        "--python",
        python,
        "--reinstall",
        "--no-deps",
        wheel,
    )


def _source_hash() -> str:
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from tests.oracle import harness

    return harness.source_hash(REPO)


def candidate(build: bool) -> None:
    if build:
        refuse_foreign_target_dir()
        before = _source_hash()
        from tests.oracle import harness

        env = snapshot_env(REPO)
        frozen = snapshot(REPO, SNAPSHOT, env=env)
        if harness.source_hash(frozen, env=env) != before:
            raise SystemExit(
                "refusing to build: the source tree changed while it was copied; rebuild cleanly"
            )
        run(
            "uv",
            "run",
            "--no-sync",
            "--project",
            REPO,
            "maturin",
            "build",
            "--release",
            "--out",
            DIST,
            cwd=frozen,
            env={**env, "CARGO_TARGET_DIR": str(SNAPSHOT / "target")},
        )
        after = _source_hash()
        if before != after:
            raise SystemExit(
                f"refusing to install: source tree changed during build ({before[:12]} != {after[:12]}); "
                "rebuild cleanly"
            )
    install_wheel(make_venv(CANDIDATE_VENV), newest_wheel())


def dev() -> None:
    """The newest dist/*.whl over the running environment, as CI installs it before the standard lane."""
    install_wheel(sys.executable, newest_wheel())


def main(argv: list[str]) -> None:
    build = "--build" in argv
    targets = [a for a in argv if a != "--build"] or ["oracle", "candidate"]
    for target in targets:
        if target == "oracle":
            oracle()
        elif target == "candidate":
            candidate(build)
        elif target == "dev":
            dev()
        else:
            raise SystemExit(f"unknown target {target!r}")


if __name__ == "__main__":
    main(sys.argv[1:])
