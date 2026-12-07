# Releasing rusty-pptx

<!-- TODO(docs): final wording of all prose on this page. Values and commands are facts; keep them. -->

## Once, by the owner

1. **GitHub.** Enable billing for Actions. The repository is private, and GitHub configures environments in a private repository only on Pro, Team or Enterprise. Either use such a plan or make the repository public.

2. **Two environments** (Settings → Environments, or):

   ```sh
   gh api -X PUT repos/AdamKrysztopa/rusty-pptx/environments/testpypi
   gh api -X PUT repos/AdamKrysztopa/rusty-pptx/environments/pypi
   ```

3. **PyPI pending publisher**, at <https://pypi.org/manage/account/publishing/>, GitHub tab:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `rusty-pptx` |
   | Owner | `AdamKrysztopa` |
   | Repository name | `rusty-pptx` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

4. **TestPyPI pending publisher**, at <https://test.pypi.org/manage/account/publishing/> (a separate account), the same form:

   | Field | Value |
   |---|---|
   | PyPI Project Name | `rusty-pptx` |
   | Owner | `AdamKrysztopa` |
   | Repository name | `rusty-pptx` |
   | Workflow name | `release.yml` |
   | Environment name | `testpypi` |

A pending publisher does not reserve the name. `rusty-pptx` returned 404 on both indexes on 2026-12-07.

No password or API token is stored anywhere.

## Each release

Before the first step: `README.md` holds no `{{FP14:` placeholder and no `TODO(`, and the version in `Cargo.toml` (`[workspace.package]`) has never been uploaded to either index. Push, and do not push again until the release is out: `release.yml` takes the wheels run of its own commit.

1. Build. Wait for the run to succeed.

   ```sh
   gh workflow run wheels.yml --ref feat/rusty-pptx-implementation
   ```

2. Publish to TestPyPI.

   ```sh
   gh workflow run release.yml --ref feat/rusty-pptx-implementation -f target=testpypi
   ```

3. Smoke install from TestPyPI, from the repository root.

   ```sh
   uv venv --python 3.13 /tmp/rusty-smoke
   uv pip install --python /tmp/rusty-smoke --no-cache --default-index https://test.pypi.org/simple/ rusty-pptx==0.1.0
   /tmp/rusty-smoke/bin/python -I tests/dist/smoke.py tests/corpus/fonts/Carlito-Regular.ttf
   rm -rf /tmp/rusty-smoke
   ```

4. Publish to PyPI. This cannot be undone: a version can be yanked, not replaced.

   ```sh
   gh workflow run release.yml --ref feat/rusty-pptx-implementation -f target=pypi
   ```

## What release.yml checks

It downloads the eight wheels, the sdist and the digest list of the wheels run, then runs `scripts/release_check.py dist --release --manifest audit/sha256.txt`. The same script runs locally on any built `dist/` (without `--release` for a partial set).

## What ships

The wheels hold the package and the licence texts. The sdist holds the build inputs and `README.md`. Neither holds `llms.txt`, `llms-full.txt` or the agent skill: pip installs nothing from an sdist beyond the built package, so no user or agent would find them there. They are read from the repository.
