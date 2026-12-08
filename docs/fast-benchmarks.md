# TODO(docs) FAST benchmarks

<!-- TODO(docs): every sentence on this page is a placeholder awaiting final wording. -->

TODO(docs) Three-way measurement of python-pptx 1.0.2 (A), the compatible `rusty_pptx` API (B)
and `rusty_pptx.fast` (C). The protocol is the FP14 amendment in
[experiments.md](experiments.md#amendments); the numbers below are generated from receipts.

## TODO(docs) Runbook

TODO(docs) Run from the repository root on the landed commit, with the release wheel in `dist/`
and no other build, test lane, download or container running.

```bash
export PYTEST_XDIST_AUTO_NUM_WORKERS=4
uv sync --python 3.13

# 1. untimed checks of sides B and C against the reference, on the wheel
uv run python scripts/oracle_envs.py candidate
uv run pytest tests/test_bench_fp14.py

# 2. one oracle and one wheel-only environment per interpreter, outside the repository
E=$(mktemp -d)
WHEEL=$PWD/$(ls dist/rusty_pptx-*.whl)
uv export -q --no-hashes --no-emit-project > "$E/constraints.txt"
for m in 3.13 3.9; do
  uv venv -q --python $m "$E/oracle-$m"
  uv pip install -q --python "$E/oracle-$m/bin/python" -c "$E/constraints.txt" \
    python-pptx==1.0.2 lxml Pillow XlsxWriter typing-extensions
  uv venv -q --python $m "$E/candidate-$m"
  uv pip install -q --no-cache --no-deps --python "$E/candidate-$m/bin/python" "$WHEEL"
done

# 3. before the window: freeze the plan (fetches the corpus, builds fixtures and expectations
#    into $STAGED, preflights)
RUN=bench/results/FP14-$(date +%Y%m%d)
STAGED=$E/staged
uv run python -m bench.fp14_run --prepare --plan $RUN/plan.json --staged "$STAGED" \
  --wheel "$WHEEL" \
  --lane 3.13:$E/oracle-3.13/bin/python:$E/candidate-3.13/bin/python \
  --lane 3.9:$E/oracle-3.9/bin/python:$E/candidate-3.9/bin/python
uv run python -m bench.fp14_run --dry-run --plan $RUN/plan.json

# 4. the quiet window: the 52 required Mac rows
uv run python -m bench.fp14_run --official --plan $RUN/plan.json --staged "$STAGED" \
  --rows required --out $RUN/receipt-1.json --deadline 13:00
#    a later window continues where the earlier receipts stopped
uv run python -m bench.fp14_run --official --plan $RUN/plan.json --staged "$STAGED" \
  --rows required --out $RUN/receipt-2.json --after $RUN/receipt-1.json --deadline 13:00
#    the deferred corpus and parse(effective=True) timings run later under the same plan, with
#    --rows deferred and every earlier receipt in --after

# 5. this page and the summary, then delete the environments and the staged inputs, once no
#    further window is planned
uv run python -m bench.fp14_report $RUN/receipt-*.json \
  --markdown docs/fast-benchmarks.md --json $RUN/summary.json
rm -rf "$E"
```

- TODO(docs) `--prepare` exits 1 when a row is blocked. It prints each blocked row and each
  side B it had to declare unavailable; read those before the window.
- TODO(docs) The plan pins the harness code (every file a run or report can execute, but not
  the wording in `bench/fp14_text.py`), the protocol settings, the wheel and the installed files,
  both environments, every staged file and the host (system, OS version, architecture, CPU, power
  source and mode). A run, a resume and the report refuse a difference. Release dispositions come
  from macOS arm64 only.
- TODO(docs) A run builds nothing: it refuses a staged directory that is not file for file the
  plan's. A block cut by the load, the deadline or a signal runs again under its number.
- TODO(docs) A row stops at a wrong result. After three failed blocks in a row it is left
  incomplete.
- TODO(docs) Linux: `bench.fp14_run --stage DIR --lane ...` on the Mac writes the fixtures;
  mount them read-only and pass `--fixtures DIR` to `--prepare` inside a
  container capped below 2 GB.
- TODO(docs) The writer jobs' package validity comes from the FAST validity tests
  (`uv run python scripts/test.py validity`), run before or after the timed window, never
  during it.

## TODO(docs) Results

<!-- fp14:summary -->
TODO(docs) No official run yet.
<!-- /fp14:summary -->
