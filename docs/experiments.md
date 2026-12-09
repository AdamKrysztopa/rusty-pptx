# Experiments: preregistered protocol

Status: preregistered on 2026-11-19, before any rusty-pptx measurement existed. The
parameters below are frozen in `bench/protocol.py`. Any later change to this file or to those
parameters goes into a dated section under **Amendments** at the end, with the reason, and the
original text stays in place.

Baseline: python-pptx 1.0.2 (sdist sha256
`479a8af0eaf0f0d76b6f00b0887732874ad2e3188230315290cd1f9dd9cc7095`). Candidate: the
rusty-pptx release wheel, imported as `rusty_pptx`.

## Hypotheses

- **H1.** rusty-pptx is at least 10 times faster than python-pptx on W1, W2 and W4.
- **H2.** rusty-pptx is not slower (speedup at least 1) on W3, W5, W6r-plain, W6r-inherited,
  W6w and W7.
- **H3.** The peak resident set size of rusty-pptx is at most that of python-pptx on every
  gated workload.
- **H4.** On every correctness measure listed below, rusty-pptx equals python-pptx.
- **H5.** rusty-pptx never crashes or hangs on corrupted input where python-pptx raises.

## Workloads

Headline sizes. Each operation has correctness evidence, computed outside the timed region.

| ID | Timed operation | Correctness evidence |
|---|---|---|
| W0 | fresh process: start → import → first `Presentation()` | none (diagnostic, not gated) |
| W1 | 200 slides: title, 5 paragraphs × 3 runs (bold/size/RGB), 10×6 populated table, one PNG; save to BytesIO | strict compare; slide/cell/run/image counts; image dedupe |
| W2 | open `deck300.pptx`; extract all run text recursively through groups and table cells | ordered text digest; counts by shape kind |
| W3 | open `deck300.pptx`; recolor and append `" ✓"` to every run; save | changed-run count; post-edit digest; strict compare |
| W4 | 50 slides × (clustered bar + line-with-markers), 4 series × 12 categories; save | strict compare incl. 100 workbooks, formulas, caches, ranges |
| W5 | open + save each of the 61 upstream `.pptx/.pptm` | per-file strict compare |
| W6r-plain / W6r-inherited | 100,000 `shape.left` reads on a plain autoshape / an inherited title placeholder | checksum, type, count |
| W6w | 100,000 `shape.name` writes, alternating values | sampled readbacks, final value |
| W7 | open `deck300.pptx`; `len(prs.slides)` | exact count; pure-open diagnostic separately |

The code of every workload is in `bench/workloads.py`. One function serves both libraries: it
receives the module root (`pptx` or `rusty_pptx`) and uses only public API, so the call trace is
identical on both sides. The exact calls:

- **W0.** `python -I -c "import <lib>; <lib>.Presentation()"`, timed from the parent process
  from spawn to exit. CPU time and peak RSS come from the child's `wait4` resource usage.
- **W1.** `Presentation()`; for each slide: `add_slide(slide_layouts[5])`, title text, a
  textbox with 5 paragraphs of 3 runs (first run bold, sizes 12/14/16 pt, an RGB colour per
  run), `add_table(10, 6)` with every cell's text set, `add_picture(bench/fixtures/img2.png)`
  (the same image on every slide, so the package holds one image part); `save(BytesIO)`.
  Evidence reopens the saved bytes: slide count, table cells, text-frame runs, pictures,
  distinct image SHA-1s.
- **W2.** `Presentation(path)`; for each slide, walk `slide.shapes`: a `GroupShape` recurses
  into `.shapes`; a shape with `has_text_frame` yields the runs of every paragraph; a shape with
  `has_table` yields the runs of every cell of every row. The operation collects `run.text` in
  document order. Shape kinds are counted by Python class name, which adds no library read.
  Evidence: number of runs, SHA-256 of the texts joined by U+001F, counts by class name.
- **W3.** The W2 walk on `Presentation(path)`; for each run,
  `run.font.color.rgb = RGBColor(0x1F, 0x6F, 0x3F)` and `run.text = run.text + " ✓"`; then
  `save(BytesIO)`. Evidence: the number of changed runs, and the W2 evidence computed on a
  reopened copy of the saved bytes.
- **W4.** `Presentation()`; for each slide on `slide_layouts[6]`, two charts
  (`COLUMN_CLUSTERED` and `LINE_MARKERS`), each from a `CategoryChartData` with 12 month
  categories and 4 series of fixed values; `save(BytesIO)`. Evidence reopens: slide, chart,
  series and point counts.
- **W5.** For each of the 61 files in `tests/corpus/upstream/` in sorted order:
  `Presentation(path)` and `save(BytesIO)`. An exception is recorded by class name and the
  loop continues. Evidence: the per-file outcome; strict compare of every saved file.
- **W6r-plain.** Outside the timed region: `Presentation()`, a slide on `slide_layouts[6]`,
  `add_shape(MSO_SHAPE.RECTANGLE, ...)`. Timed: 100,000 reads of `shape.left`, summed.
  Evidence: the sum, the type name of the value, the count.
- **W6r-inherited.** As W6r-plain, but the shape is `slide.shapes.title` of a slide on
  `slide_layouts[5]`, whose position is inherited from the layout.
- **W6w.** The W6r-plain shape; timed: 100,000 writes of `shape.name`, alternating `"even"` and
  `"odd"`, reading the name back every 10,000th write. Evidence: the sampled readbacks, the
  count, the final name.
- **W7.** `len(Presentation(path).slides)`. **W7-open** (diagnostic, not gated):
  `Presentation(path)` only.

Saving workloads compute their evidence by reopening the saved bytes, never by touching the
objects the timed operation used. This matters because reads can mutate a presentation (the
first `prs.slides` access renames slide parts, formatting getters create XML), so the harness
must add no reads to the timed object graph.

### Scale points

W1, W2, W3 and W7 at 10, 100, 300, 1,000 and 5,000 slides; W4 at 5, 50 and 250 slides. W2, W3
and W7 use the deck of that size (`deck10`, `deck100`, `deck300`, `deck1000`, `deck5000`). The
scale points are not gated; T32 fits a scaling exponent per library.

## Fixtures

Built by `bench/fixtures.py` with python-pptx 1.0.2 from a fixed seed: slides on seven
layouts, titles and body placeholders with 2–6 paragraphs of 1–4 styled runs (bold, italic,
size, RGB, a few whitespace-only runs, non-ASCII words), group shapes nested up to three
levels deep with autoshapes and textboxes, tables of 3–8 rows by 3–6 columns, pictures from
three committed PNGs, chevrons with text, and notes on about one slide in ten. The ZIP clock is
frozen during save so the file is reproducible.

Two hashes are pinned. The *content* hash covers member names, member order and uncompressed
bytes, so it does not depend on the zlib build. The *file* hash covers the exact bytes produced
on the reference machine. `bench/fixtures.py` refuses a fixture whose content hash differs.

| Fixture | Slides | Seed | In git | Content sha256 | File sha256 (reference machine) |
|---|---|---|---|---|---|
| deck10 | 10 | 10 | yes | `64c4d82aad972e4ea63c7d56884e7ba1ab09e476d70658402ebb2f77fc68a981` | `645f41a97258fca753b47e5e7b185ef1d1b7b997a8faac4990bb929db96bfc51` |
| deck100 | 100 | 100 | yes | `1a59f60f4a6ffa14fa0015b2c47a0da46bfe26bca4c1a977ca4e074092ce7e1e` | `d141c64ea42165e89923010e352bffa748ea219068ee8586fbcf1fcf3acc76fa` |
| deck300 | 300 | 300 | yes | `8c34127de7a77ce48908909d95913c5f915070db5d44869beb0c502a6159d553` | `4bf6c5776e1ff57a523465e7f673aa6f3242244aa19aa0250a7ca359c0680d76` |
| deck1000 | 1,000 | 1000 | built on demand | `f10d384092dc3dcfa3c682f613f7e76975e04b02fcdcc45c8ad6c4117cd98110` | `6f9019b83f3765bdda05da61433c4dec6b5286e5f334adbf3ad2a0b05be995df` |
| deck5000 | 5,000 | 5000 | built on demand | `119d7560805c88a7d576ee9cd916cd9cecaf0954626dfeed96ddc816b2132742` | `c465841e9114d3bef98ff3e4e99f099ba6c3086d20a8af20c58a35db376fc507` |
| deck300b | 300 | 3002 | built on demand | `7c41f13faa9eaa7176b2a56cd18be4e462e65a6a3e6fff1fe5f27674d6511efe` | `cc2c8dded56a369dbcd75fcea4c7577e815393ef484c84d4e0f5565044dc5370` |

`deck300b` is reserved for the confirmation run after a missed gate (see **Miss protocol**).
No workload, tuning step or probe may use it before then.

## Procedure

1. Both sides use the same GIL-enabled interpreter, machine, storage and power settings. The
   candidate is the release wheel: its sha256 is recorded (`--wheel`) and the imported module's
   `__file__` is checked to come from the installed wheel, not the source tree.
2. Fixtures are built before any timing, outside the timed region.
3. Short operations repeat complete, independent operations on fresh objects inside one timed
   block, so that the timed region is at least 100 ms; the per-operation time is reported.
   The number of repetitions per side is fixed per workload and size from one calibration run
   (`ceil(0.1 s / time of one operation)`). Each repetition runs its untimed preparation, then
   `gc.collect()`, then the timed operation; only the operation is timed.
4. Three unmeasured warm-up blocks per side, then **30 paired blocks in seeded randomized
   AB/BA order** (15 of each, shuffled with seed `1119` keyed by workload and size). Each side
   of each block is a fresh process.
5. Recorded per side and block: wall time (`perf_counter`), process CPU time (`process_time`,
   all threads), peak RSS in bytes (macOS `ru_maxrss` as bytes, Linux `ru_maxrss` KiB × 1024,
   Windows `PeakWorkingSetSize`), RSS after import, import time, output bytes, evidence. Peak
   RSS is read after the timed repetitions and before the evidence is computed.
6. Environment metadata: CPU model and count, memory, OS, Python version and build, GIL state,
   power source (`pmset -g batt` on macOS, AC state on Linux), CPU governor or power mode,
   load average, every relevant package version (python-pptx, lxml, Pillow, XlsxWriter,
   openpyxl, pyperf), the sha256 of each installed distribution's `RECORD`, the `uv.lock` hash,
   the candidate wheel hash, and the git commit.
7. A workload whose 30 blocks would take more than 10 minutes stops after the block that
   passes 10 minutes, but never before 5 blocks; the result says so.
8. W6 gets an additional `pyperf --rigorous` diagnostic per side; it is not part of the gate.
9. Machines: macOS arm64 is the reference machine for claims; Linux x86-64 is the second
   machine. Pythons 3.9 and 3.13.

Correctness evidence is compared per block: the evidence dictionaries must be equal, and every
saved package goes through the strict comparator `tests/oracle/canon.compare` (embedded
workbooks compared by workbook facts, since XlsxWriter stamps creation times). In a
baseline-only run the comparison is against the first block, as a determinism check.

## Analysis

`bench/analyze.py` does the following for the gated family: the time hypotheses of the nine
gated workloads (W1, W2, W4 against 10; W3, W5, W6r-plain, W6r-inherited, W6w, W7 against 1)
and the RSS hypothesis of each of those nine workloads, 18 hypotheses in total, all at their
headline sizes.

1. For each block *i*, the paired log ratio is `r_i = log(t_base_i / t_cand_i)` of the
   per-operation wall times (for RSS, `log(rss_base_i / rss_cand_i)`).
2. The point estimate is `exp(median(r))`.
3. The median is resampled 10,000 times over blocks with replacement (seed `20261119`, keyed by
   hypothesis name). The lower bound at level *a* is the resampled median at sorted index
   `floor(a × 10,000)`.
4. Holm step-down across the 18 hypotheses. Order by the share of resampled medians below
   `log(threshold)`, smallest first; a hypothesis whose workload failed correctness takes
   share 1. At step *j* (0-based) the level is `0.05 / (18 − j)`. The hypothesis holds when its
   lower bound at that level is at least `log(threshold)`. At the first one that does not hold,
   that one and all later ones are *unproven*, with bounds reported at that step's level.
5. H1 holds for a workload when its speedup bound is ≥ 10; H2 when it is ≥ 1; H3 when the RSS
   ratio upper bound (`exp(−lower bound)`, candidate over baseline) is ≤ 1.
6. A correctness failure in any block marks the workload **INVALID**; its timing makes no
   claim. A bound on the wrong side of its threshold means the claim is **unproven**.
7. All runs are published, including misses and invalid runs.

## Correctness measures (H4)

Behave 973/973; contract-ledger rows closed with evidence over total rows; upstream unit-test
rules satisfied; zoo-sweep members compared; setter-matrix cells; mutation score of the core;
strict-compare pass rate over the upstream corpus, the real corpus and the holdout scripts;
Open XML SDK issue parity; LibreOffice open rate; the manual PowerPoint record.

## Robustness (H5)

The T33 corrupted-corpus outcome table; fuzzing hours without a panic; thread stress; RSS
under add/delete churn.

## Miss protocol

A missed gate is reported as missed. The allowed levers are: batching extraction in Rust,
wrapper allocation, the part-level parallelism threshold, the deflate backend, and a
serialization cache. Any lever change is followed by a confirmation run on fresh fixtures
(`deck300b.pptx`, seed 3002) so that results are not tuned on the test set. Every run is kept.

## Feasibility probes

Each probe runs before the design depends on it, and has a stop rule fixed here. Results go
to `docs/benchmarks.md` § Prototypes, separate from workload results. Probe code lives in
`probes/` for one commit and is then deleted; git history keeps it.

- **P1 binding.** A `cp39-abi3` extension (PyO3 0.30.1) with one native getter/setter, one
  Python-declared mixin subclass shaped like `class LineSeries(_native._LineSeries,
  _MarkerMixin)` instantiated from Rust, and one native collection registered as
  `collections.abc.Sequence`. Measure per-call and per-construction cost against `Py::new` of
  the plain native class. **Stop rule:** more than 100 ns extra per object → flatten that
  class and add a divergence entry.
- **P2 parse/edit/save slice** on `deck300.pptx`: quick-xml 0.42 parse of every part whose
  content type has a registered part class, serial against 2 and 4 scoped threads, for
  inflate + check + build and for deflate; deflate backends zlib-rs and miniz_oxide (via
  flate2) at level 6, Python's default; output sizes; python-pptx open and save of the same
  deck for scale. **Decision rule:** choose the backend with the lower deflate time unless its
  output is more than 1% larger; use threads only above the part count where 2 threads beat
  serial by at least 20%.
- **P3 workbook.** rust_xlsxwriter 0.103.0 build of the 4 × 12 chart workbook against
  XlsxWriter producing the same cells and number formats. **Stop rule:** if the Rust build is
  not faster per workbook, W4's 10× target depends on other work and this is reported.
- **P4 fonts.** Skrifa hinted metrics with `kern` reproducing Pillow 13.0.0 BASIC-layout
  `ImageFont.getbbox` (the measurement in python-pptx's `fit_text` path,
  `pptx/text/layout.py`), on Carlito, DejaVu Sans and Noto Sans (public) and `calibriz.ttf`
  (private lane), 200 strings × sizes 1–18 pt. Report the exact-match rate per font and
  `PIL.features.check("raqm")` on each CI OS. **Stop rule:** below 100% exact → the `fit_text`
  equality claim is withheld and FreeType needs a decision; FreeType is not added without
  that decision.

## Threats to validity

Printed with every result:

- Single-author workloads; mitigated by the T32 holdout scripts.
- Timer noise on short operations; mitigated by in-block repetition to at least 100 ms.
- File-cache state: fixtures are read from disk and are warm after the warm-up blocks.
- Deflate backend and compression level change both time and output size.
- The baseline depends on Pillow, lxml and Python versions; these are locked in `uv.lock`
  and recorded with every run.
- Other processes on the machine; load average is recorded, and the paired AB/BA design
  spreads slow drift over both sides.
- CI noise: CI enforces only a loose regression bound; claims come from the reference machine.

## How to run

```
uv sync --python 3.13
uv run python -m bench.fixtures                                    # verify committed decks
uv run python -m bench.fixtures deck1000 deck5000                  # build on-demand decks
uv run python -m bench.run --lib pptx --out baseline.json           # baseline, all points
uv run python -m bench.run --lib pptx --lib rusty_pptx --headline --wheel <wheel> --out run.json
uv run python -m bench.analyze run.json --render docs/benchmarks.md
```

## Amendments

### 2026-11-19: W6 pyperf command (no parameter changed)

Procedure step 8 had no command. It is
`uv run python -m bench.run --pyperf <W6 workload> <lib> --rigorous -o <file>.json`, which times
one `shape.left` read (W6r) or one `shape.name` write (W6w) per loop on the W6 preparation.
Reason: the diagnostic was preregistered but not yet runnable. No hypothesis, threshold,
workload, size or analysis step changed.

### 2026-11-19 (2): review fixes before any candidate run

These come from the T08 task review. No hypothesis, threshold, workload, workload size or
fixture changes. Each item says what is added or replaced and why. Where an item replaces a
rule above, that rule is superseded; its text stays above as written.

1. **P2 decision rule replaced (controller ruling R15).** The rule "use threads only above
   the part count where 2 threads beat serial by at least 20%" is replaced by: *open and save
   use up to 4 scoped threads above a measured part-count threshold; below it they run
   serially.* Parts are assigned to threads largest-first by uncompressed size. Reason: the
   first P2 run split members round-robin by index, which put every slide on one thread and
   every `.rels` on the other (365 KB against 1,687 KB of XML with two threads), so its
   thread results measured the partition, not the threads.
2. **Small samples cannot certify.** A gated hypothesis with fewer than 30 paired blocks, or
   one stopped by the time budget, is *unproven* whatever its bound. In addition, the bound
   at each Holm level is the smaller of the bootstrap bound (Analysis step 3) and the exact
   sign-test bound: the order statistic X₍ₖ₎ of the paired log ratios for the largest *k*
   with P(Bin(n, ½) ≤ k − 1) ≤ level, or −∞ if there is none. Holm order uses the larger of
   the two p-values. Reason: with 5 blocks the bootstrap alone gives far too narrow bounds at
   levels near 0.05/18.
3. **Every preregistered gate stays in the family.** The family always has the 18
   hypotheses. A gated workload that is missing from the results, whose calibration or
   warm-up failed, or with any block whose side crashed, hung (no result within 1,800 s) or
   produced no sample, is INVALID with p = 1 and still counts in *k*. A failing side is
   recorded as a failed block and the run continues.
4. **Calibration and the 100 ms floor.** The repetition count comes from the median of 5
   warm repetitions in one process (after the untimed warm operation of item 5), aiming at
   1.25 × 100 ms. Every side of every block records whether its timed region reached
   100 ms. A gated hypothesis with any block below 100 ms is unproven.
5. **First-use imports are excluded.** Each child process runs one complete, untimed warm
   operation before the timed repetitions, and every module a workload uses is resolved in
   `prepare`. The child records any module first imported inside the timed region (expected:
   none). W0 remains the cold-start measurement. Reason: W4's first `add_chart` imported
   `pptx.chart.xlsx` and `xlsxwriter` inside the timed region (about 5–10% of W4).
6. **Machine load.** Each side of each block records the 1-minute load average when it
   starts. Official runs (`--official`) wait up to 15 minutes before each side for the
   1-minute load to drop to **2.0 or less** on the reference machine. A gated hypothesis with
   any side started above 2.0 is unproven. The T08 baseline was measured while other tasks
   loaded the machine. The official baseline is a full rerun under this ceiling; until then,
   the T08 numbers are provisional (see `docs/benchmarks.md`).
7. **Determinism check in baseline-only runs.** Each block's evidence is compared with
   block 0's, as well as its saved packages, for every workload. Any difference marks the
   block incorrect.
8. **Bound label.** Result tables call the bound "bound at Holm level (bootstrap ∧ sign
   test)". Holm-adjusted percentile bounds are not simultaneous confidence intervals in the
   strict sense; the decision procedure controls the family-wise error of the claims.

### 2026-11-24: holdout frozen (no parameter changed)

The holdout set is frozen. `bench/holdout/MANIFEST.sha256`, sha256
`f753b7e121d7f12f370f381d7a6fe73e335dbeb6cd3957fb10b529ce0246e2d1`, lists 15 files under
`bench/holdout/`. The holdout scripts were written by an author who had not seen
`bench/workloads.py`, `bench/results/`, `docs/benchmarks.md` or the T31 brief and plan.
The freeze precedes every candidate run of T31.

From this commit, `bench/holdout/` is read-only. No holdout script is edited to make a
candidate pass; a difference is filed against the task that owns the behaviour (H6).

The slide delete and duplicate scripts follow python-pptx's documented recipes, which use
private members (`_sldIdLst`, `_spTree`, `_element`, `drop_rel`). A candidate that lacks one
of these members produces a finding in the corresponding script. The holdout's
strict-equality tests run whenever a candidate is importable; they skip only when no
candidate exists.

### 2026-12-07 Benchmark protocol for the two rusty-pptx APIs

This protocol was registered before the first measurements of either rusty-pptx API on these
jobs. It supplements the W0–W7 workloads and uses the settings in `bench/protocol.py`.

**Implementations.** A is python-pptx 1.0.2. B runs the same reference code with the
compatible `rusty_pptx` API. C uses `rusty_pptx.fast`. Each interpreter has a separate
environment with only the rusty-pptx wheel installed for B and C. For `thumbnail`, A uses
Python's ZIP library and B has no equivalent.

**Required measurements.** Each row covers one job and input on one interpreter. The plan
calls for 30 paired blocks per row on CPython 3.13 and 3.9 on macOS arm64.
The 20 jobs use the inputs defined in `bench/fp14_jobs.py`.

| Input | Jobs |
|---|---|
| 300-slide deck | `parse`, `json`, `text`, `markdown`, `replace_text`, `select_slides`, `split` |
| Media deck | `inventory`, `metadata`, `thumbnail`, `extract_media`, `set_core_properties` |
| Chart deck | `chart_data` |
| 100 decks of 100 slides each | `search` |
| 10 decks of 100 slides each | `parse_many`, `to_json_many`, `extract_text_many` |
| Two revisions of a 300-slide deck | `diff` |
| 20-slide template | `fill_template` |
| Three 12-slide decks | `merge` |

The plan also requires `parse` and `json` on `deck1000`, `deck5000`, and the media deck
on both interpreters. That gives 52 required rows. The supplemental plan specifies 6 blocks
per job and deck for `parse` and `json` on 12 external decks. It also includes
`parse(effective=True)` on the inheritance deck. The pickle round trip checks correctness only.

**Corpus sample.** A deck is eligible if the pinned manifest marks it `ok` and python-pptx
can open it on both interpreters. Select four decks from each source (POI, LibreOffice, and
Open XML SDK). Take the deck with the most slides first. In SHA-256 order, take the first
remaining deck with charts, then one with notes, then one with media. Fill any open slots
with the next decks in SHA-256 order.

**Schedule and warm-up.** Each block runs the implementations one at a time, each in a fresh
`python -I` process. Every ordering occurs equally often. The shuffle uses `ORDER_SEED` and
the row key. In place of step 4 of the main procedure, each implementation starts each row
with an untimed preflight check that records imports. Under the original rule, the median
of five calibration repetitions set the count for 125 ms of work. Three verified warm-up blocks
precede the measured blocks. Workers preload the recorded modules. Loading a new module
during a warm-up or measured block fails the sample.

**Time and peak memory.** `perf_counter_ns` measures wall time and `process_time_ns`
measures CPU time. Both cover one complete operation, from opening the first input until
the result is materialized or the output files are closed. The fast API produces the same
plain records as the reference. For `chart_data`, that includes both the tree and the CSV.
The worker reads peak resident memory (RSS) immediately after the first repetition, while
the result is still in memory. It checks each result after timing and releases it before
the next repetition.

**Validity.** Each implementation must match the expected output from the reference. A
separate process checks saved packages. A wrong result invalidates the row. An execution
failure or a timed sample shorter than 100 ms leaves the row incomplete. The runner and
report use raw sample records for these checks. If any declared implementation fails
preflight, the row is blocked. Only the thumbnail and slide operations allow an
unavailable implementation.

**Load.** The runner waits for the 1-minute load average to fall to 2.0 or less before
starting a sample. If a timed sample records a higher load, the runner discards the block.
On resume, blocks interrupted by load, the deadline, or a signal keep their original numbers.

**Memory ceiling.** Every 100 ms, a separate process asks the kernel for the memory footprint
of each monitored process and its descendants, including builders and verifiers. If any exceeds
1536 MiB, the monitor stops the process tree. After exit, a missing peak RSS reading
(`ru_maxrss`) or one above the ceiling also invalidates the row. On macOS, the monitor
cannot enforce the ceiling at allocation time.

**Polling cost (2026-12-07).** A diagnostic on CPython 3.13 alternated 100 ms and 1 s
polling intervals for `parse` on `deck300`. It ran each implementation in the table ten times
at each interval. One poll used 8 µs of CPU time. The 1-minute load average reached 2.4.

| Implementation | Median time per operation, 100 ms polling | Median time per operation, 1 s polling | Change with 100 ms polling |
|---|---|---|---|
| python-pptx | 472.82 ms | 470.97 ms | +0.4% |
| `rusty_pptx.fast` | 50.51 ms | 50.56 ms | −0.1% |

**Run conditions.** `--prepare` stages the inputs and expected results before timing. The
plan records the benchmark code and settings, installed package, staged files, OS and
version, architecture, CPU, power source, and power mode. New and resumed runs must match
the plan. The report checks that receipts share the same plan and host. `--rows required`
selects the 52 required macOS rows. Linux timings were deferred.

**Performance claims.** For each required row, the lower bound on paired wall-time speedup
(`t_A/t_C`) must be at least 10x. The upper bound on the paired peak RSS ratio
(`RSS_C/RSS_A`) must be at most 1.0. `bench.analyze` applies the Holm step-down procedure
across both measures for every required row, including missing and invalid rows.
Only macOS arm64 results determine the verdict. A job passes when every required row
meets both bounds. An invalid row invalidates the job's claim. A missed bound rules out a
claim. Incomplete evidence or a comparison the Holm procedure never reaches leaves the
claim unproven.

**Amendment of 2026-12-09 (repetition counts).** The 2026-12-08 run (`132071b2`) showed
that the original count could yield blocks shorter than 100 ms. The amended rule discarded
the first of five calibration repetitions and used the fastest of the remaining four to
set the count. The warm-up check raised that count if the fastest repetition seen would
put a block under 100 ms.

The amended run reattempted all 52 required rows and completed 50. The two 5,000-slide JSON
rows stopped during calibration because python-pptx exceeded the 1536 MiB memory ceiling.
Its peak RSS reached 1628 MiB on CPython 3.13 and 1608 MiB on CPython 3.9. The run did
not time the deferred corpus or `parse(effective=True)` rows.

**Amendment of 2026-12-09 (warm-up threshold).** After the amended run, the protocol raised
the warm-up threshold from 100 ms to 112.5 ms for future runs. The 2026-12-09 results used
the 100 ms threshold. For the timing observations behind both amendments, see
[Protocol changes](fast-benchmarks.md#protocol-changes).
