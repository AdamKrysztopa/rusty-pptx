# Compatibility

## Distribution

Status on 2026-11-26. The `rusty-pptx` package is a native Rust extension implementing the `python-pptx` `1.0.2` API for reading and writing PowerPoint `.pptx` files. Its import name is `rusty_pptx`. It has no runtime Python dependencies.

The distribution configuration uses one wheel per platform for CPython's stable ABI (`cp39-abi3`), for Python `3.9` or later. Supported minors are `3.9` to `3.15`.

Platforms configured in `.github/workflows/wheels.yml`:

- macOS `arm64` (`11.0+`) and `x86_64` (`10.12+`).
- `manylinux2014` (glibc `2.17`): `x86_64` and `aarch64`.
- `musllinux` `1.2`: `x86_64` and `aarch64`.
- Windows `x86_64`.
- Windows `arm64`: CPython `3.11+`; the workflow installs CPython from `3.11` there.

A source distribution (sdist) is also configured.

The workflow runs only on manual dispatch. Its token is read-only, and it has no publishing step. It has not run yet. Nothing has been published. Availability of the name on PyPI has not been checked.

Only the macOS `arm64` wheel and the sdist have been checked locally. All other platforms are withheld until the workflow has run. These local checks passed:

- Wheel metadata and contents.
- Stable ABI audit with `abi3audit` `0.0.26`, with no violations.
- Extension linkage: only the system libraries `libSystem` and `libiconv`.
- Installation by file path with no dependencies, followed by smoke cases on CPython `3.9` to `3.15`: default template, image, chart with workbook, movie, embedded object, notes, element edit and font file.
- A wheel built from the unpacked sdist outside the repository, with no package index and Cargo offline, passed the smoke cases on CPython `3.13`. The crates had already been downloaded.

A wheel contains the extension, Python modules, `.pyi` stubs, `py.typed`, the default template, icons and licence texts. The licence texts are `LICENSE` and `LICENSES/`, under `dist-info/licenses`. `LICENSES/SOURCES.toml` lists third-party sources. `scripts/check_notices.py` fails when a source lacks its licence. Neither the wheel nor the sdist contains `calibriz.ttf` or test decks.

The package declares the licence expression `MIT`. Third-party parts keep their own licences.

Building from the sdist needs Rust `1.98` or later and maturin `1.16` or later. Cargo downloads dependencies from crates.io. Only the patched `skrifa` is vendored in the sdist.

Free-threaded CPython is not supported. pip finds no usable wheel there and builds the sdist. That build stops with an error stating that free-threaded CPython is not supported. This was checked locally with CPython `3.14.2` free-threaded.

The development environment uses Pillow to compare image and font behaviour. It pins Pillow `13.0.0` only for Python `3.11` and later. On Python `3.9` and `3.10`, it installs another Pillow release.

## Optional dependency for custom chart workbooks

The default chart writer generates embedded Excel workbooks in Rust. If you subclass a chart workbook writer and override a worksheet hook such as `_open_worksheet` or `_write_series`, install XlsxWriter in the Python environment running your code.

```sh
python -m pip install XlsxWriter
```

Calling the default `_open_worksheet` hook directly also requires XlsxWriter. See [DIV-087](divergences.md#div-087-chart-workbook-worksheet-hooks-require-xlsxwriter).

## Rust API at `1.0`

The crate is `rusty-pptx-core`, imported as `rusty_pptx_core`. Its interface is low level. This list records what a Rust caller can do at `1.0`.

`crates/rusty-pptx-core/tests/rust_api.rs` shows these operations from Rust alone:

- Open the default template with `Package::default_template`, or a deck from bytes or a path, and save it.
- Add a slide by combining `Package::next_partname`, `Package::add_part`, `slide::sld_xml`, relationships, `ct_presentation::get_or_add_sldIdLst`, `slide::next_slide_id` and `slide::add_sld_id`.
- Copy a layout's placeholders one by one with `slide::ph_elms`, `slide::ph_spec` and `slide::add_placeholder`. The caller supplies each shape's name and gets its id from `shapes::next_shape_id`. Set and read placeholder text with `text::set_frame_text` and `text::frame_text`.
- Add a movie with `shapes::movie::add_movie` and an embedded object with `shapes::ole::add_ole_object`.
- Write chart XML from the caller's own implementation of `ChartSource`. Attach it as a chart part with `chart::part::add_chart_part`, replace its series data with `chart::rewriter::replace_series_data`, and read it with `chart::chart::Chart` and `chart::category::Categories`. The test passes placeholder bytes as the workbook.

`crates/rusty-pptx-core/tests/xlsx_differential.rs` shows public functions for chart workbooks from caller-prepared input: `chart::xlsx::category_workbook`, `xy_workbook` and `bubble_workbook`, followed by `Workbook::into_xlsx`.

These operations are missing from the core today and live in the Python binding:

- A presentation object and a single call that adds a slide.
- Cloning a layout's placeholders and naming the new shapes.
- A function that builds a text box or an autoshape. The XML templates `shapes::TEXTBOX_SP_TMPL` and `shapes::AUTOSHAPE_SP_TMPL` are public, but nothing fills them.
- A single call that adds a picture or a table.
- Applying text fitting to a text frame. `fonts::fit::best_fit_font_size` computes a size; the caller applies it.

## Robustness runs (T33b)

Historical measurements on macOS arm64, CPython 3.13.18 and python-pptx 1.0.2. The runs have mixed source and harness provenance; they do not establish an exact-tree gate.

Corrupted-corpus differential. Seed 33, indices 0 to 10,199 (3 receipts of 3,400), eight base decks, five kinds of damage (bit flip, truncation, removed, duplicated and 1 MiB entries), each deck read at the package level and as a presentation, one process per side in its own environment.

| Outcome | Package level | Presentation level |
|---|---|---|
| opened and saved equal | 4,975 | 4,385 |
| same exception (type, phase, message and what was read) | 5,225 | 5,815 |
| different exception | 0 | 0 |
| different saved package or different reading | 0 | 0 |
| candidate crash, hang or memory | 0 | 0 |
| oracle crash, hang or memory | 0 | 0 |

Fuzz, historical report (raw logs unavailable), one process per target, 600 s each, seed 33, nightly-2026-09-01 with overflow checks.

| Target | Runs | Peak RSS | Result |
|---|---|---|---|
| `xml_parse` | 5,113,330 | 810 MB | no panic, no hang |
| `package_open` | 1,167,420 | 863 MB | no panic, no hang |
| `image_probe` | 3,785,535 | 1,222 MB | no panic, no hang |
| `xpath` | 12,501,593 | 1,419 MB | no panic, no hang; 1 regression input replayed |

State machine, historical report (raw log unavailable), seed 33, 1,800 s, 220 examples of 30 steps per round, every rule module: 31 rounds, 6,662 programs, 174,400 steps, 0 replays cut by the budget, 0 differences.

Threads, historical report (raw logs unavailable), 150,000 rounds per scenario: `one_package` 1,200,000 operations in 365 s, `adoption` 1,350,000 in 277 s, `mixed` 1,950,000 in 391 s; no hang, error or lost shape.

The historical 100,000-cycle report recorded 22 of 23 churn kinds within python-pptx's footprint. The `chart-shape` workload exceeded it by 0.5 to 2 MB. In the reviewed fix's macOS chart-only run, final footprint at 100,000 cycles was 27.67 MB against python-pptx's 38.45 MB, and malloc bytes in use after collection were 8.44 MB against 9.55 MB. Kernel peak footprint was 29.05 MB against 53.12 MB. The release-wide churn run is pending.

Mutation testing, `cargo-mutants` 27.1.0 on `rusty-pptx-core`, unit tests of the library plus the named integration targets. Five selected files, 1,097 mutants, 105 unviable. The combined score includes survivor reruns with different test selectors and is not a whole-core score.

| File | Viable | Caught | Timeout | Missed |
|---|---|---|---|---|
| `opc/packuri.rs` | 90 | 89 | 0 | 1 |
| `opc/package.rs` | 178 | 129 | 3 | 46 |
| `oxml/simpletypes.rs` | 193 | 184 | 0 | 9 |
| `xml/name.rs` | 271 | 226 | 15 | 30 |
| `coreprops.rs` | 260 | 256 | 0 | 4 |
| total | 992 | 884 | 18 | 90 |

Score: 89.1% (timeouts are not counted as caught; 90.9% if they were).

## Interoperability runs (T34)

The runs used macOS arm64, CPython 3.13, LibreOffice 26.8.3.1, Poppler `pdftoppm` 26.08.0, Pillow 13.0.0 and the Open XML SDK validator in `tools/validator`. `python-pptx` 1.0.2 and `rusty_pptx` each ran in its own interpreter.

The corpus contained 22 public decks authored for the tests under the MIT license, with 58 slides in total. Authors used LibreOffice 26.8.3.1 for 12 decks and PowerPoint 16.94 for 10.

| Trait | Decks per trait |
|---|---:|
| Extensions | 17 |
| Shapes | 10 |
| Notes | 9 |
| Media | 8 |
| Text | 7 |
| Charts, transitions | 5 |
| Groups, tables, hyperlinks | 3 |
| Macro-enabled (`.pptm`) | 2 |
| Unicode, layouts | 1 |

The corpus had no Keynote or Google Slides decks. Claims for both were withheld for lack of evidence. No LibreOffice resave was used as a substitute.

Both libraries opened and saved every deck at the package and presentation levels, yielding 44 saves per side. Presentation reads covered slides, shapes, text, tables, groups, notes, charts and pictures.

Strict comparison covered member names, content types, relationships including rIds, XML trees and payloads.

| Equal save pairs | Different reading | Different exception |
|---:|---:|---:|
| 44 of 44 | 0 | 0 |

The comparison reported 5 of 5 planted differences across a member name, a content type, a relationship ID, an XML tree and a payload.

Each `rusty_pptx` save was paired with the `python-pptx` save of the same input. lxml re-parsed every XML part. SDK issues were matched by issue ID and path.

Each headless LibreOffice conversion used a fresh profile, a unique output directory and a timeout. The check required a non-empty PDF with one page per visible slide, or one page for a deck without slides.

| Source | Pairs | lxml failures | SDK issues, rusty_pptx saves | SDK issues, python-pptx saves | SDK issues only in rusty_pptx saves | Conversions with expected page count | PDF pages |
|---|---:|---:|---:|---:|---:|---:|---:|
| Real corpus saves | 44 | 0 | 32 | 32 | 0 | 44 | 116 |
| Oracle scenario saves | 402 | 0 | 1,684 | 1,684 | 0 | 402 | 691 |
| Holdout script outputs | 22 | 0 | 249 | 249 | 0 | 22 | 131 |
| Workload outputs W1, W3, W4 | 3 | 0 | 60 | 60 | 0 | 3 | 30 |
| T33b equal saves† | 50 | 6 (all 6 also failed in the paired `python-pptx` save) | 14 | 14 | 0 | 43 (the other 7 failed the same way in both saves) | 71 |

† The 60 damaged-deck cases (seed 33) tested at two levels yielded 120 results. Both sides produced equal saves in 50 cases and raised the same exception in 70. The outcomes differed in 0 of the 120 results. In this row only, an lxml or LibreOffice problem counts against `rusty_pptx` only if the paired `python-pptx` save does not have it. A tool failure always counts (`soffice` missing or failing to start, a timeout, an exit code other than 0 or 1, empty or non-PDF output, or a PDF with no readable pages). Both saves had a problem in 13 of the 50 pairs (6 lxml parse failures and 7 LibreOffice conversion or slide-list failures). In 0 pairs, only the `rusty_pptx` save had a problem. The last column reports 71 PDF pages.

Render comparison covered 38 decks and 206 pages. Both libraries supplied saves for each deck. LibreOffice converted the saves to PDF, then `pdftoppm` rendered PNGs at 50 dpi.

| Render source | Decks |
|---|---:|
| Corpus saves | 22 |
| Holdout outputs | 13 |
| Workload outputs | 3 |

A pixel differed when any RGB channel differed by more than 8 of 255. A page passed when at most 0.1% of its pixels differed.

| Pages passed | Largest share of differing pixels on any page |
|---:|---:|
| 206 of 206 | 0.0% |

A page with a deliberately changed first text run exceeded the limit.

LibreOffice opening a package is not evidence that PowerPoint opens it without repair. Only the manual record is.

Manual desktop PowerPoint open, edit and save record, with any repair prompt: pending (needs the T35 candidate wheel).
