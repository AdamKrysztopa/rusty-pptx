# Releasing rusty-pptx

## One-time setup for the repository owner

1. Enable billing for GitHub Actions. The repository is private. To use environments, select a Pro, Team, or Enterprise plan or make the repository public.

2. Create the `testpypi` and `pypi` environments under **Settings → Environments** or run these commands.

   ```sh
   gh api -X PUT repos/AdamKrysztopa/rusty-pptx/environments/testpypi
   gh api -X PUT repos/AdamKrysztopa/rusty-pptx/environments/pypi
   ```

3. Register a pending publisher with the values below. Use the GitHub tab in [PyPI publishing settings](https://pypi.org/manage/account/publishing/).

   | Field | Value |
   |---|---|
   | PyPI Project Name | `rusty-pptx` |
   | Owner | `AdamKrysztopa` |
   | Repository name | `rusty-pptx` |
   | Workflow name | `release.yml` |
   | Environment name | `pypi` |

4. Sign in to your separate TestPyPI account. Register a pending publisher with the values below using the same GitHub tab in [TestPyPI publishing settings](https://test.pypi.org/manage/account/publishing/).

   | Field | Value |
   |---|---|
   | PyPI Project Name | `rusty-pptx` |
   | Owner | `AdamKrysztopa` |
   | Repository name | `rusty-pptx` |
   | Workflow name | `release.yml` |
   | Environment name | `testpypi` |

A pending publisher does not reserve the project name. Both indexes returned 404 for `rusty-pptx` on 2026-12-07.

Publishing this way requires no stored password or API token.

## Each release

Before the first step: `README.md` holds no `{{FP14:` placeholder and no `TODO(`, and the version in `Cargo.toml` (`[workspace.package]`) has never been uploaded to either index.

Push the release commit. Wait until publication before pushing again. `release.yml` uses the successful wheels run for that commit.

1. Start the build and wait for it to succeed.

   ```sh
   gh workflow run wheels.yml --ref feat/rusty-pptx-implementation
   ```

2. Publish to TestPyPI.

   ```sh
   gh workflow run release.yml --ref feat/rusty-pptx-implementation -f target=testpypi
   ```

3. From the repository root, install the package from TestPyPI and run the smoke test.

   ```sh
   uv venv --python 3.13 /tmp/rusty-smoke
   uv pip install --python /tmp/rusty-smoke --no-cache --default-index https://test.pypi.org/simple/ rusty-pptx==0.1.0
   /tmp/rusty-smoke/bin/python -I tests/dist/smoke.py tests/corpus/fonts/Carlito-Regular.ttf
   rm -rf /tmp/rusty-smoke
   ```

4. Publish to PyPI. Publication is permanent. You can yank a version, but PyPI prevents replacing its files.

   ```sh
   gh workflow run release.yml --ref feat/rusty-pptx-implementation -f target=pypi
   ```

## What release.yml checks

The workflow downloads the eight wheels, the source distribution (sdist), and the list of digests from the wheels run. It then runs `scripts/release_check.py dist --release --manifest audit/sha256.txt`. You can run the same script locally on any built `dist/` directory. Omit `--release` for a partial set.

## What ships

The wheels contain the package and its license texts. The sdist contains the build inputs and `README.md`. When installing from an sdist, pip installs only the built package. The repository provides `llms.txt`, `llms-full.txt`, and the agent skill separately from both distributions.
