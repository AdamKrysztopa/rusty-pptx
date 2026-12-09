# rusty-pptx 0.1.0 benchmarks

These benchmarks compare python-pptx 1.0.2 (A), the compatible `rusty_pptx` API (B), and
`rusty_pptx.fast` (C). A and B run the same code. For thumbnails, A uses Python's ZIP library
and B has no equivalent. See the [results by job](#results).

## Reproducing the benchmark

Start at the repository root with the revision you want to measure and its release wheel in
`dist/`. Keep other builds, tests, downloads, and containers idle during timing. For inputs
and pass criteria, see the
[benchmark protocol](experiments.md#2026-12-07-benchmark-protocol-for-the-two-rusty-pptx-apis).

```bash
export PYTEST_XDIST_AUTO_NUM_WORKERS=4
uv sync --python 3.13

# 1. Check both APIs in the wheel against the reference before timing.
uv run python scripts/oracle_envs.py candidate
uv run pytest tests/test_bench_fp14.py

# 2. Create separate reference and wheel environments for each interpreter outside the repository.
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

# 3. Before timing, fetch the corpus, stage fixtures and expected results in $STAGED,
#    check each implementation, and record the plan.
RUN=bench/results/FP14-$(date +%Y%m%d)
STAGED=$E/staged
uv run python -m bench.fp14_run --prepare --plan $RUN/plan.json --staged "$STAGED" \
  --wheel "$WHEEL" \
  --lane 3.13:$E/oracle-3.13/bin/python:$E/candidate-3.13/bin/python \
  --lane 3.9:$E/oracle-3.9/bin/python:$E/candidate-3.9/bin/python
uv run python -m bench.fp14_run --dry-run --plan $RUN/plan.json

# 4. Run the 52 required macOS rows while the host is idle.
uv run python -m bench.fp14_run --official --plan $RUN/plan.json --staged "$STAGED" \
  --rows required --out $RUN/receipt-1.json --deadline 13:00
#    Resume in a later window using the previous receipt.
uv run python -m bench.fp14_run --official --plan $RUN/plan.json --staged "$STAGED" \
  --rows required --out $RUN/receipt-2.json --after $RUN/receipt-1.json --deadline 13:00
#    To time the deferred corpus and parse(effective=True) rows under the same plan,
#    use --rows deferred and pass every earlier receipt to --after.

# 5. Write the report, summary, and results table. Remove the environments and staged
#    inputs after the last timing window.
git rev-parse HEAD > $RUN/harness-revision.txt
uv run python -m bench.fp14_report $RUN/receipt-*.json \
  --markdown $RUN/fp14-report.md --json $RUN/summary.json --results docs/fast-benchmarks.md
rm -rf "$E"
```

- `--prepare` lists preflight failures and exits with status 1 if any row is blocked.
  Check the `--dry-run` output for rows where the compatible API is unavailable.
- The plan records the benchmark code, protocol settings, wheel, installed package files,
  interpreter environments, and staged files. It also records the host OS and version,
  architecture, CPU, power source, and power mode. A new or resumed run checks these against
  the plan. Report wording in `bench/fp14_text.py` can change independently.
- To report on older receipts after the benchmark code has changed, pass
  `--pinned-at $(cat $RUN/harness-revision.txt)`. The report checks the code hashes at that
  revision and compares each setting recorded in the plan with its current value.
- A timed run uses the staged files and verifies their hashes before starting. On resume,
  a block interrupted by high load, the deadline, or a signal keeps its original number.
- A wrong result invalidates the row immediately. Three consecutive failed blocks leave
  the row incomplete.
- For Linux, run `bench.fp14_run --stage DIR --lane ...` on the Mac. Mount the fixtures
  read-only in a container with a memory limit below 2 GB. Pass `--fixtures DIR` to
  `--prepare` inside the container. Only macOS arm64 results count toward a release verdict.
- Run `uv run python scripts/test.py validity` before or after the timing window to check
  the packages produced by jobs that write presentations.

## Protocol changes

**Repetition counts (2026-12-09).** The original rule used the median of 5 calibration
repetitions to target 125 ms per block. In the 2026-12-08 run (`132071b2`), python-pptx took
about 43 ms per operation during calibration for `extract_media/media` on CPython 3.13.
It took about 28 ms per operation during timing, so some blocks fell below 100 ms.

The 2026-12-09 run discarded the first calibration repetition and used the fastest of the
remaining four to set the count. After warm-up, the runner multiplied that count by the
fastest repetition seen, including warm-ups. If the estimate fell below 100 ms, it raised
the count to target 125 ms and repeated warm-up. It allowed up to 4 warm-up rounds and
fixed the count only after the check passed. The report cannot combine receipts from the
two versions.

**Warm-up threshold (2026-12-09).** A block can run faster during timing than during warm-up.
For future runs, the warm-up check requires 112.5 ms, halfway between the 100 ms timed-block
minimum and the 125 ms target. The results below used the 100 ms check.

## Results

<!-- fp14:results -->
The 2026-12-09 run on macOS arm64 used python-pptx 1.0.2 as the reference. The thumbnail reference used Python's ZIP library. Each figure is a geometric mean over 30 paired blocks. Speedup is reference wall time divided by API wall time. Above 1x, the API was faster. The memory ratio compares the peak resident set size (RSS) of `rusty_pptx.fast` with the reference. Below 1.0, `fast` used less memory.

Each verdict covers every required input for that `rusty_pptx.fast` job on both interpreters. To pass, each row needs a speedup lower bound of at least 10x and a peak RSS ratio upper bound of at most 1.0.

### CPython 3.13

| Job | Input | `rusty_pptx` | `rusty_pptx.fast` | Peak RSS (`fast`/reference) | Verdict for `fast` |
|---|---|---|---|---|---|
| parse | deck300 | 2.8x | 9.6x | 0.92 | misses 10x or peak RSS target, no claim |
| json | deck300 | 2.6x | 38.5x | 0.69 | invalid required row, no claim |
| text | deck300 | 3.0x | 16.8x | 0.84 | meets 10x and peak RSS targets |
| markdown | deck300 | 2.0x | 24.0x | 0.84 | meets 10x and peak RSS targets |
| inventory | media | 1.5x | 51.9x | 0.26 | meets 10x and peak RSS targets |
| metadata | media | 1.5x | 243.5x | 0.26 | meets 10x and peak RSS targets |
| thumbnail (A uses Python's ZIP library) | media | — | 2.5x | 1.51 | misses 10x or peak RSS target, no claim |
| extract_media | media | 1.0x | 0.96x | 0.26 | misses 10x or peak RSS target, no claim |
| chart_data | charts | 5.3x | 22.0x | 0.76 | meets 10x and peak RSS targets |
| search | batch100 | 3.8x | 22.4x | 0.14 | meets 10x and peak RSS targets |
| parse_many | batch10 | 3.4x | 11.2x | 0.74 | misses 10x or peak RSS target, no claim |
| to_json_many | batch10 | 3.1x | 75.6x | 0.50 | meets 10x and peak RSS targets |
| extract_text_many | batch10 | 4.1x | 20.2x | 0.60 | meets 10x and peak RSS targets |
| replace_text | deck300 | 2.6x | 13.7x | 0.67 | meets 10x and peak RSS targets |
| set_core_properties | media | 1.3x | 66.0x | 0.25 | meets 10x and peak RSS targets |
| diff | deck300+edited | 3.7x | 64.1x | 0.70 | meets 10x and peak RSS targets |
| fill_template | template20 | 2.3x | 11.1x | 0.96 | meets 10x and peak RSS targets |
| select_slides | deck300 | 0.97x | 17.5x | 0.68 | meets 10x and peak RSS targets |
| split | deck300 | 2.8x | 8.2x | 0.67 | misses 10x or peak RSS target, no claim |
| merge | merge3 | 2.1x | 16.8x | 0.87 | meets 10x and peak RSS targets |

### CPython 3.9

| Job | Input | `rusty_pptx` | `rusty_pptx.fast` | Peak RSS (`fast`/reference) | Verdict for `fast` |
|---|---|---|---|---|---|
| parse | deck300 | 2.8x | 7.6x | 0.91 | misses 10x or peak RSS target, no claim |
| json | deck300 | 2.5x | 42.8x | 0.60 | invalid required row, no claim |
| text | deck300 | 3.1x | 19.3x | 0.82 | meets 10x and peak RSS targets |
| markdown | deck300 | 2.0x | 27.1x | 0.81 | meets 10x and peak RSS targets |
| inventory | media | 2.0x | 70.6x | 0.26 | meets 10x and peak RSS targets |
| metadata | media | 2.3x | 390.7x | 0.26 | meets 10x and peak RSS targets |
| thumbnail (A uses Python's ZIP library) | media | — | 3.5x | 1.55 | misses 10x or peak RSS target, no claim |
| extract_media | media | 1.3x | 1.1x | 0.26 | misses 10x or peak RSS target, no claim |
| chart_data | charts | 5.2x | 21.7x | 0.73 | meets 10x and peak RSS targets |
| search | batch100 | 3.6x | 25.3x | 0.20 | meets 10x and peak RSS targets |
| parse_many | batch10 | 3.2x | 8.1x | 0.95 | misses 10x or peak RSS target, no claim |
| to_json_many | batch10 | 3.0x | 83.0x | 0.63 | meets 10x and peak RSS targets |
| extract_text_many | batch10 | 4.0x | 22.7x | 0.44 | meets 10x and peak RSS targets |
| replace_text | deck300 | 2.7x | 15.9x | 0.63 | meets 10x and peak RSS targets |
| set_core_properties | media | 1.3x | 64.7x | 0.17 | meets 10x and peak RSS targets |
| diff | deck300+edited | 3.7x | 69.7x | 0.67 | meets 10x and peak RSS targets |
| fill_template | template20 | 2.5x | 13.1x | 0.92 | meets 10x and peak RSS targets |
| select_slides | deck300 | 1.2x | 19.6x | 0.64 | meets 10x and peak RSS targets |
| split | deck300 | 3.2x | 9.2x | 0.64 | misses 10x or peak RSS target, no claim |
| merge | merge3 | 2.2x | 18.9x | 0.86 | meets 10x and peak RSS targets |

For each required row that did not pass, the first number is the lower bound on speedup. The second is the upper bound on the peak RSS ratio. Rows without bounds give the reason.

- parse (misses 10x or peak RSS target, no claim): 3.13/parse/deck300: 9.6× / 0.917; 3.9/parse/deck300: 7.51× / 0.911; 3.13/parse/deck1000: 9.84× / 0.798; 3.13/parse/deck5000: 5.54× / 0.724; 3.9/parse/deck1000: 6.9× / 0.803; 3.9/parse/deck5000: 5.1× / 0.744
- json (invalid required row, no claim): 3.13/json/deck5000: no bounds — python-pptx exceeded the memory ceiling: high-water mark 1628 MiB, ceiling 1536 MiB; 3.9/json/deck5000: no bounds — python-pptx exceeded the memory ceiling: high-water mark 1608 MiB, ceiling 1536 MiB
- thumbnail (misses 10x or peak RSS target, no claim): 3.13/thumbnail/media: 2.5× / 1.51; 3.9/thumbnail/media: 3.4× / 1.55
- extract_media (misses 10x or peak RSS target, no claim): 3.13/extract_media/media: 0.762× / 0.254; 3.9/extract_media/media: 0.963× / 0.254
- parse_many (misses 10x or peak RSS target, no claim): 3.9/parse_many/batch10: 8.1× / 0.96
- split (misses 10x or peak RSS target, no claim): 3.13/split/deck300: 8.09× / 0.669; 3.9/split/deck300: 9.06× / 0.635
<!-- /fp14:results -->
