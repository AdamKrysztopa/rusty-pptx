//! Text extents against Pillow 13.0.0 BASIC layout, recorded by scripts/gen_font_expected.py.

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

use rusty_pptx_core::fonts::{Font, FontError, SizedFont};
use serde_json::Value;

#[derive(PartialEq, Eq)]
struct FontStamp {
    len: u64,
    modified: Option<std::time::SystemTime>,
    #[cfg(unix)]
    identity: (u64, u64),
}

impl FontStamp {
    fn of(path: &Path) -> std::io::Result<FontStamp> {
        let meta = std::fs::metadata(path)?;
        #[cfg(unix)]
        let identity = {
            use std::os::unix::fs::MetadataExt;
            (meta.dev(), meta.ino())
        };
        Ok(FontStamp {
            len: meta.len(),
            modified: meta.modified().ok(),
            #[cfg(unix)]
            identity,
        })
    }
}

/// Local equivalent of python-pptx's `_Fonts.fonts` cache, kept scoped to one test rather than
/// process-global state in `rusty-pptx-core`.
#[derive(Default)]
struct FontCache {
    files: HashMap<OsString, (FontStamp, Font)>,
    sized: HashMap<(OsString, u32), SizedFont>,
}

impl FontCache {
    fn rendered_size(
        &mut self,
        path: &Path,
        text: &str,
        point_size: u32,
    ) -> Result<(i64, i64), FontError> {
        let key = (path.as_os_str().to_owned(), point_size);
        let font = match self.sized.entry(key) {
            Entry::Occupied(entry) => entry.into_mut(),
            Entry::Vacant(entry) => {
                let stamp = FontStamp::of(path)?;
                let font = match self.files.get(path.as_os_str()) {
                    Some((kept, font)) if *kept == stamp => font.clone(),
                    _ => {
                        let font = Font::open(path)?;
                        self.files
                            .insert(path.as_os_str().to_owned(), (stamp, font.clone()));
                        font
                    }
                };
                entry.insert(font.at_size(point_size)?)
            }
        };
        font.rendered_size(text)
    }
}

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

struct Lane {
    name: &'static str,
    expected: PathBuf,
    font_dir: PathBuf,
}

#[derive(Default)]
struct Tally {
    rows: Vec<String>,
    mismatches: Vec<String>,
}

impl Tally {
    fn run(&mut self, lane: &Lane) {
        let data: Value =
            serde_json::from_str(&std::fs::read_to_string(&lane.expected).unwrap()).unwrap();
        let strings: Vec<&str> = data["strings"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s.as_str().unwrap())
            .collect();
        let sizes: Vec<u32> = data["sizes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as u32)
            .collect();
        let rendered_count = data["rendered_strings"].as_u64().unwrap() as usize;
        let fonts = data["fonts"].as_object().unwrap();
        assert!(!fonts.is_empty(), "{}: no fonts recorded", lane.name);
        let mut cache = FontCache::default();
        for (file, expected) in fonts {
            let font = Font::open(&lane.font_dir.join(file)).unwrap();
            let (mut exact, mut total) = (0usize, 0usize);
            for (si, &size) in sizes.iter().enumerate() {
                let mut sized = font.at_size(size).unwrap();
                for (ti, text) in strings.iter().enumerate() {
                    let want = as_ints(&expected["bbox"][si][ti]);
                    let got = sized.bbox(text).unwrap();
                    let got = vec![got.left, got.top, got.right, got.bottom];
                    total += 1;
                    if got == want {
                        exact += 1;
                    } else {
                        self.mismatches.push(format!(
                            "{file} size {size} {text:?}: bbox {got:?}, Pillow {want:?}"
                        ));
                    }
                    if ti < rendered_count {
                        let want = as_ints(&expected["rendered"][si][ti]);
                        let (w, h) = cache
                            .rendered_size(&lane.font_dir.join(file), text, size)
                            .unwrap();
                        total += 1;
                        if vec![w, h] == want {
                            exact += 1;
                        } else {
                            self.mismatches.push(format!(
                                "{file} size {size} {text:?}: rendered ({w}, {h}), python-pptx {want:?}"
                            ));
                        }
                    }
                }
            }
            self.rows.push(format!(
                "{}: {file} {exact}/{total} exact ({:.2}%)",
                lane.name,
                100.0 * exact as f64 / total as f64
            ));
        }
    }
}

fn as_ints(v: &Value) -> Vec<i64> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|n| n.as_i64().unwrap())
        .collect()
}

fn report(tally: &Tally) {
    for row in &tally.rows {
        eprintln!("{row}");
    }
    assert!(
        tally.mismatches.is_empty(),
        "{} mismatches, first: {:#?}",
        tally.mismatches.len(),
        &tally.mismatches[..tally.mismatches.len().min(20)]
    );
}

#[test]
fn widths_heights_match_pillow() {
    let root = repo();
    let mut tally = Tally::default();
    tally.run(&Lane {
        name: "public",
        expected: root.join("tests/corpus/font_metrics_expected.json"),
        font_dir: root.join("tests/corpus/fonts"),
    });
    report(&tally);
}

/// What the private lane does when it runs: `Err` is a failure. The lane is ignored in a
/// plain `cargo test`; once it is asked for (`--include-ignored`, `--ignored`) data that is
/// absent is a failure, unless `RUSTY_PPTX_SKIP_PRIVATE_LANE` says it may be skipped.
fn private_lane_verdict(data_present: bool, skip_requested: bool) -> Result<bool, &'static str> {
    match (data_present, skip_requested) {
        (true, _) => Ok(true),
        (false, true) => Ok(false),
        (false, false) => Err(
            "tests/private/calibriz.ttf or tests/private/font_metrics_expected.json is absent; \
             restore them (scripts/vendor_upstream.py) or set RUSTY_PPTX_SKIP_PRIVATE_LANE=1",
        ),
    }
}

#[test]
fn absent_private_lane_data_is_a_failure_unless_skipped() {
    assert_eq!(private_lane_verdict(true, false), Ok(true));
    assert_eq!(private_lane_verdict(true, true), Ok(true));
    assert_eq!(private_lane_verdict(false, true), Ok(false));
    assert!(private_lane_verdict(false, false).is_err());
}

/// calibriz.ttf is not redistributable; CI restores it and records its lane.
#[test]
#[ignore = "needs tests/private/calibriz.ttf and tests/private/font_metrics_expected.json"]
fn widths_heights_match_pillow_private() {
    let root = repo();
    let lane = Lane {
        name: "private",
        expected: root.join("tests/private/font_metrics_expected.json"),
        font_dir: root.join("tests/private"),
    };
    let present = lane.font_dir.join("calibriz.ttf").is_file() && lane.expected.is_file();
    let skip = std::env::var_os("RUSTY_PPTX_SKIP_PRIVATE_LANE").is_some();
    match private_lane_verdict(present, skip) {
        Err(message) => panic!("{message}"),
        Ok(false) => {
            eprintln!("private lane skipped on request");
            return;
        }
        Ok(true) => {}
    }
    let mut tally = Tally::default();
    tally.run(&lane);
    report(&tally);
}

/// Pillow 13.0.0 probe: Carlito-Bold `getbbox("A")` works at 54075 px and raises
/// `OSError('invalid argument')` at 54076 px, where the hinted advance reaches 32768 px;
/// `ImageFont.truetype(path, 65536)` raises `OSError('invalid pixel size')`.
#[test]
fn size_limits_match_pillow() {
    let font = Font::open(&repo().join("tests/corpus/fonts/Carlito-Bold.ttf")).unwrap();
    assert!(font.at_size(54075).unwrap().bbox("A").is_ok());
    let err = font.at_size(54076).unwrap().bbox("A").unwrap_err();
    assert_eq!(err.to_string(), "invalid argument");
    assert_eq!(
        font.at_size(54076).unwrap().bbox("").unwrap(),
        Default::default()
    );
    let err = font.at_size(65536).err().unwrap();
    assert_eq!(err.to_string(), "invalid pixel size");
}

/// Pillow 13.0.0 probe on Carlito-Bold with maxp.numGlyphs (byte 380) lowered to 2781,
/// which makes the first component of `Á` invalid, at 54076 px: `getbbox("AÁ")` and
/// `getbbox("ÁA")` raise `OSError('invalid composite glyph')` and `getbbox("A")` raises
/// `OSError('invalid argument')`. The advance check belongs to the second pass
/// (`FT_Get_Glyph`), after every glyph loaded once.
#[test]
fn advance_overflow_waits_for_the_second_pass() {
    let mut data = std::fs::read(repo().join("tests/corpus/fonts/Carlito-Bold.ttf")).unwrap();
    data[380..382].copy_from_slice(&2781u16.to_be_bytes());
    let font = Font::from_bytes(data).unwrap();
    let mut sized = font.at_size(54076).unwrap();
    let mut message = |text| sized.bbox(text).unwrap_err().to_string();
    assert_eq!(message("A"), "invalid argument");
    assert_eq!(message("AÁ"), "invalid composite glyph");
    assert_eq!(message("ÁA"), "invalid composite glyph");
}

struct Mutants {
    sizes: Vec<u32>,
    texts: Vec<String>,
    entries: Vec<Value>,
}

impl Mutants {
    /// A file written by scripts/gen_font_mutants.py.
    fn load(file: &str) -> Mutants {
        let bytes = std::fs::read(repo().join(file)).unwrap();
        let text = if file.ends_with(".gz") {
            let mut text = String::new();
            std::io::Read::read_to_string(&mut flate2::read::GzDecoder::new(&bytes[..]), &mut text)
                .unwrap();
            text
        } else {
            String::from_utf8(bytes).unwrap()
        };
        let data: Value = serde_json::from_str(&text).unwrap();
        let sizes = data["sizes"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_u64().unwrap() as u32)
            .collect();
        let texts = data["texts"]
            .as_array()
            .unwrap()
            .iter()
            .map(|v| v.as_str().unwrap().to_owned())
            .collect();
        let entries = data["mutants"].as_array().unwrap().clone();
        Mutants {
            sizes,
            texts,
            entries,
        }
    }

    /// What getbbox gives for each size and text, with a fresh font per size.
    fn outcome(&self, data: Vec<u8>) -> Value {
        let font = match Font::from_bytes(data) {
            Ok(font) => font,
            Err(e) => return serde_json::json!({ "open": format!("OSError: {e}") }),
        };
        let mut result = serde_json::Map::new();
        for &size in &self.sizes {
            let row: Vec<Value> = match font.at_size(size) {
                Err(e) if e.to_string() == "invalid pixel size" => {
                    result.insert(size.to_string(), Value::String(format!("OSError: {e}")));
                    continue;
                }
                Err(e) => return serde_json::json!({ "open": format!("OSError: {e}") }),
                Ok(mut sized) => self
                    .texts
                    .iter()
                    .map(|text| match sized.bbox(text) {
                        Ok(b) => serde_json::json!([b.left, b.top, b.right, b.bottom]),
                        Err(e) => Value::String(format!("OSError: {e}")),
                    })
                    .collect(),
            };
            result.insert(size.to_string(), Value::Array(row));
        }
        Value::Object(result)
    }

    /// The same sequence through `rendered_size`, whose fonts live as long as the
    /// process, as python-pptx's `_Fonts.fonts` do: each call continues the hinting
    /// state the previous calls at that size left.
    fn rendered(&self, path: &Path) -> Value {
        let mut cache = FontCache::default();
        let mut result = serde_json::Map::new();
        for &size in &self.sizes {
            let row: Vec<Value> = self
                .texts
                .iter()
                .map(|text| match cache.rendered_size(path, text, size) {
                    Ok((w, h)) => serde_json::json!([w, h]),
                    Err(e) => Value::String(format!("OSError: {e}")),
                })
                .collect();
            result.insert(size.to_string(), Value::Array(row));
        }
        Value::Object(result)
    }
}

fn mutant_bytes(mutant: &Value) -> Vec<u8> {
    let base = mutant["base"].as_str().unwrap();
    let fonts = repo().join("tests/corpus/fonts").join(base);
    let path = if fonts.exists() {
        fonts
    } else {
        repo().join("tests/corpus/mini").join(base)
    };
    let mut bytes = std::fs::read(path).unwrap();
    for edit in mutant["edits"].as_array().unwrap() {
        bytes[edit[0].as_u64().unwrap() as usize] = edit[1].as_u64().unwrap() as u8;
    }
    bytes
}

/// `getbbox` outcomes as python-pptx's `_rendered_size` turns them into EMU.
fn as_rendered(outcome: &Value) -> Value {
    let emu = |px: i64| (px as f64 / 72.0 * 914400.0) as i64;
    let rows = outcome.as_object().unwrap().iter().map(|(size, row)| {
        let Some(row) = row.as_array() else {
            return (size.clone(), row.clone());
        };
        let cells = row.iter().map(|cell| match cell {
            Value::Array(_) => {
                let b = as_ints(cell);
                serde_json::json!([emu(b[2] - b[0]), emu(b[3] - b[1])])
            }
            error => error.clone(),
        });
        (size.clone(), Value::Array(cells.collect()))
    });
    Value::Object(rows.collect())
}

/// Fonts with damaged hinting bytecode, recorded by scripts/gen_font_mutants.py, match
/// Pillow through `getbbox` and python-pptx through `rendered_size`. The two cases affected
/// by the width of `FT_Long` use a live Pillow receipt on Windows (DIV-041).
#[test]
fn damaged_bytecode_matches_pillow() {
    let mutants = Mutants::load("tests/corpus/font_mutants_expected.json");
    let live = std::env::var_os("RUSTY_PPTX_FT_LONG_ORACLE").map(|path| {
        let bytes = std::fs::read(path).expect("read the live FT_Long Pillow receipt");
        serde_json::from_slice::<Value>(&bytes).expect("valid JSON in the Pillow receipt")
    });
    #[cfg(windows)]
    assert!(
        live.is_some(),
        "Windows font tests need RUSTY_PPTX_FT_LONG_ORACLE. Generate the receipt with \
         scripts/gen_font_mutants.py --live-ft-long-output"
    );
    let dir = std::env::temp_dir().join(format!("rusty-pptx-font-mutants-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let mut failures = Vec::new();
    for mutant in &mutants.entries {
        let id = mutant["id"].as_str().unwrap();
        let expected = match &live {
            Some(measured) if mutant.get("ft_long_32").is_some() => measured
                .get(id)
                .unwrap_or_else(|| panic!("live Pillow receipt is missing {id}")),
            _ => &mutant["pillow"],
        };
        let bytes = mutant_bytes(mutant);
        let got = mutants.outcome(bytes.clone());
        if got != *expected {
            failures.push(format!("{id}: getbbox {got}"));
        }
        if expected.get("open").is_none() {
            let path = dir.join(format!("{id}.ttf"));
            std::fs::write(&path, bytes).unwrap();
            let got = mutants.rendered(&path);
            if got != as_rendered(expected) {
                failures.push(format!("{id}: rendered_size {got}"));
            }
        }
    }
    std::fs::remove_dir_all(&dir).unwrap();
    assert!(failures.is_empty(), "{failures:#?}");
}

/// The three bytecode corpora of T22a (scripts/gen_font_corpora.py, seeded): 8,000 fonts with
/// 1 to 128 damaged bytes in `fpgm`, `prep`, `cvt `, `maxp` or the instructions of a glyph,
/// each measured as Pillow measures it or refused with Pillow's error.
#[test]
fn damaged_bytecode_corpora_match_pillow() {
    let names = ["implementer", "seed4242", "round1"];
    let results: Vec<(usize, Vec<String>)> = std::thread::scope(|scope| {
        let handles: Vec<_> = names
            .iter()
            .map(|name| {
                scope.spawn(move || {
                    let corpus = Mutants::load(&format!("tests/corpus/font_corpus_{name}.json.gz"));
                    let failures = corpus
                        .entries
                        .iter()
                        .filter_map(|mutant| {
                            let got = corpus.outcome(mutant_bytes(mutant));
                            (got != mutant["pillow"])
                                .then(|| format!("{}: {got}", mutant["id"].as_str().unwrap()))
                        })
                        .collect();
                    (corpus.entries.len(), failures)
                })
            })
            .collect();
        handles.into_iter().map(|h| h.join().unwrap()).collect()
    });
    let total: usize = results.iter().map(|(n, _)| n).sum();
    let failures: Vec<&String> = results.iter().flat_map(|(_, f)| f).collect();
    assert_eq!(total, 8000);
    assert!(
        failures.is_empty(),
        "{} of {total}: {failures:#?}",
        failures.len()
    );
}

/// Damaged fonts whose divergence is still open: every listed mutant of
/// tests/corpus/font_tables_pending.json keeps the outcome pinned for `div`, and no
/// other mutant carries `div`.
fn pending_for_t22c(div: &str, ids: &str) {
    let mutants = Mutants::load("tests/corpus/font_tables_pending.json");
    let listed: Vec<&str> = ids.split_whitespace().collect();
    let recorded: Vec<&str> = mutants
        .entries
        .iter()
        .filter(|m| m["divergence"] == div)
        .map(|m| m["id"].as_str().unwrap())
        .collect();
    assert_eq!(recorded, listed, "{div}: mutants recorded for the entry");
    let mut failures = Vec::new();
    for mutant in mutants.entries.iter().filter(|m| m["divergence"] == div) {
        let id = mutant["id"].as_str().unwrap();
        let got = mutants.outcome(mutant_bytes(mutant));
        if got == mutant["pillow"] {
            failures.push(format!("{id}: matches Pillow now; close {div}"));
        } else if got != mutant["rusty"] {
            failures.push(format!("{id}: pinned outcome changed to {got}"));
        }
    }
    assert!(failures.is_empty(), "{div}: {failures:#?}");
}

#[cfg(not(windows))]
#[test]
fn wide_interpreter_values_pending() {
    pending_for_t22c(
        "DIV-047",
        "
        t22c_wide_coordinates_c01332_Carlito-Italic t22c_wide_coordinates_c04927_NotoSans-BoldItalic
        t22c_wide_coordinates_c09278_Carlito-Bold t22c_wide_coordinates_c10315_Carlito-BoldItalic
        t22c_wide_coordinates_c03446_NotoSans-Italic t22c_wide_coordinates_c06011_NotoSans-Italic
        ",
    );
}

/// Fonts with no `fpgm` and at most 7 bytes of `prep` are hinted by FreeType's automatic
/// hinter, whose diacritic handling is part of 2.14: the corpus fonts with those tables
/// renamed away measure as in Pillow.
#[test]
fn autohinted_fonts_match_pillow() {
    let mutants = Mutants::load("tests/corpus/font_tables_expected.json");
    let autohinted: Vec<&Value> = mutants
        .entries
        .iter()
        .filter(|m| m["id"].as_str().unwrap().contains("_autohinted_"))
        .collect();
    assert!(
        autohinted.len() >= 13,
        "{} autohinted mutants",
        autohinted.len()
    );
    let mut failures = Vec::new();
    for mutant in autohinted {
        let id = mutant["id"].as_str().unwrap();
        let got = mutants.outcome(mutant_bytes(mutant));
        if got != mutant["pillow"] {
            failures.push(format!("{id}: getbbox {got}"));
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// Pillow's FreeType links HarfBuzz, which gives the glyphs of GSUB features such as
/// `sups` and `subs` a style of their own unless the feature's positioning lookups move
/// them too. The corpus font NotoSans with its programs renamed away is autohinted;
/// superscripts and subscripts measure as in Pillow 13.0.0 (values recorded from it).
#[test]
fn autohinted_feature_glyphs_match_pillow() {
    let mutants = Mutants::load("tests/corpus/font_tables_expected.json");
    let mutant = mutants
        .entries
        .iter()
        .find(|m| m["id"] == "t22d_autohinted_NotoSans-Regular")
        .unwrap();
    let font = Font::from_bytes(mutant_bytes(mutant)).unwrap();
    let cases: [(u32, &str, [i64; 4]); 12] = [
        (9, "x\u{b2}", [0, 2, 8, 10]),
        (9, "m\u{b3}", [0, 3, 12, 10]),
        (9, "\u{b9}", [-1, 2, 3, 10]),
        (12, "H\u{2082}O", [0, 4, 22, 15]),
        (12, "\u{2070}\u{2080}", [0, 2, 8, 15]),
        (12, "n\u{2074}", [0, 3, 12, 13]),
        (12, "\u{207f}", [0, 6, 6, 13]),
        (18, "x\u{b2}", [0, 4, 17, 20]),
        (18, "H\u{2082}O", [0, 7, 35, 23]),
        (18, "\u{2083}", [0, 14, 7, 23]),
        (33, "m\u{b3}", [0, 8, 43, 36]),
        (33, "H\u{2082}O", [0, 12, 62, 40]),
    ];
    let mut failures = Vec::new();
    for (size, text, pillow) in cases {
        let b = font.at_size(size).unwrap().bbox(text).unwrap();
        let got = [b.left, b.top, b.right, b.bottom];
        if got != pillow {
            failures.push(format!("{text:?} at {size}: {got:?}, Pillow {pillow:?}"));
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// Blue-zone strings of complex scripts hold multi-character clusters (a consonant with
/// its vowel sign) that HarfBuzz shapes with the script's own rules: under it Kannada MN's
/// U+0CB8 U+0CBE gives glyphs 316 and 528 where the character map has 168 and 172.
/// Malayalam MN shapes its conjuncts (U+0D1A U+0D4D U+0D1A) into one glyph with `morx`.
/// Both are macOS system fonts, checked where present; the boxes are Pillow 13.0.0's,
/// probe: scripts/probe_font_clusters_bbox.py, on the six inputs below.
#[test]
fn autohinted_complex_script_clusters_match_pillow() {
    let faces = [
        (
            "/System/Library/Fonts/Supplemental/Kannada MN.ttc",
            [
                (9, "\u{0c9f}", [0, 3, 7, 9]),
                (12, "\u{0c8c}", [0, 5, 9, 12]),
                (12, "\u{0c8e}", [0, 5, 9, 11]),
            ],
        ),
        (
            "/System/Library/Fonts/Supplemental/Malayalam MN.ttc",
            [
                (9, "\u{0d17}", [0, 4, 7, 11]),
                (12, "\u{0d1a}", [-1, 7, 10, 13]),
                (12, "\u{0d38}", [0, 6, 14, 14]),
            ],
        ),
    ];
    let mut failures = Vec::new();
    for (path, cases) in faces {
        let Ok(font) = Font::open(Path::new(path)) else {
            assert!(
                !Path::new(path).exists(),
                "{path} is present but not measured"
            );
            continue;
        };
        for (size, text, pillow) in cases {
            let b = font.at_size(size).unwrap().bbox(text).unwrap();
            let got = [b.left, b.top, b.right, b.bottom];
            if got != pillow {
                failures.push(format!("{text:?} at {size}: {got:?}, Pillow {pillow:?}"));
            }
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// Trattatello, a macOS system font, checked where present. It has a `morx` table, so
/// HarfBuzz shapes the blue-zone strings of the `smcp` style with AAT and never with GSUB:
/// they come out unchanged, FreeType finds no blue zones for that style and leaves a
/// dozen glyphs (dotted capital I, the infinity sign, old-style digits) unhinted. The
/// three expected boxes are Pillow 13.0.0's `getbbox` for those inputs, from the probe
/// scripts/probe_font_smallcap_bbox.py run on .venv-oracle.
#[test]
fn autohinted_small_capital_glyphs_match_pillow() {
    let path = "/System/Library/Fonts/Supplemental/Trattatello.ttf";
    let Ok(font) = Font::open(Path::new(path)) else {
        assert!(
            !Path::new(path).exists(),
            "{path} is present but not measured"
        );
        return;
    };
    let cases: [(u32, &str, [i64; 4]); 3] = [
        (12, "\u{130}stanbul", [0, 3, 35, 15]),
        (12, "\u{130}", [0, 4, 4, 15]),
        (9, "\u{221e}", [0, 7, 7, 11]),
    ];
    let mut failures = Vec::new();
    for (size, text, pillow) in cases {
        let b = font.at_size(size).unwrap().bbox(text).unwrap();
        let got = [b.left, b.top, b.right, b.bottom];
        if got != pillow {
            failures.push(format!("{text:?} at {size}: {got:?}, Pillow {pillow:?}"));
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// NotoSans-Regular without its hinting programs and with one `morx` or `GPOS` table that
/// HarfBuzz 14.5.0 accepts or rejects, recorded by scripts/gen_font_aat_expected.py: the
/// automatic hinter shapes with AAT only when HarfBuzz keeps a `morx` or `mort` table, and
/// reads positioning lookups only from a `GPOS` table HarfBuzz keeps.
#[test]
fn harfbuzz_table_acceptance_matches_pillow() {
    let data: Value = serde_json::from_str(
        &std::fs::read_to_string(repo().join("tests/corpus/font_aat_expected.json")).unwrap(),
    )
    .unwrap();
    let sizes: Vec<u32> = data["sizes"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_u64().unwrap() as u32)
        .collect();
    let texts: Vec<&str> = data["texts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_str().unwrap())
        .collect();
    let mut failures = Vec::new();
    for case in data["cases"].as_array().unwrap() {
        let id = case["id"].as_str().unwrap();
        let base = std::fs::read(
            repo()
                .join("tests/corpus/fonts")
                .join(case["base"].as_str().unwrap()),
        )
        .unwrap();
        let mut tables: Vec<([u8; 4], Vec<u8>)> = Vec::new();
        let count = usize::from(u16::from_be_bytes([base[4], base[5]]));
        for k in 0..count {
            let at = 12 + 16 * k;
            let tag: [u8; 4] = base[at..at + 4].try_into().unwrap();
            let offset = u32::from_be_bytes(base[at + 8..at + 12].try_into().unwrap()) as usize;
            let length = u32::from_be_bytes(base[at + 12..at + 16].try_into().unwrap()) as usize;
            let dropped = case["without"]
                .as_array()
                .unwrap()
                .iter()
                .any(|w| w.as_str().unwrap().as_bytes() == tag);
            if !dropped {
                tables.push((tag, base[offset..offset + length].to_vec()));
            }
        }
        for (tag, hex) in case["tables"].as_object().unwrap() {
            let bytes: Vec<u8> = (0..hex.as_str().unwrap().len() / 2)
                .map(|i| u8::from_str_radix(&hex.as_str().unwrap()[2 * i..2 * i + 2], 16).unwrap())
                .collect();
            let tag: [u8; 4] = tag.as_bytes().try_into().unwrap();
            tables.retain(|(t, _)| *t != tag);
            tables.push((tag, bytes));
        }
        tables.sort_by_key(|(tag, _)| *tag);
        let n = tables.len();
        let power = 1usize << (usize::BITS - 1 - n.leading_zeros());
        let mut font = Vec::new();
        font.extend(0x0001_0000u32.to_be_bytes());
        font.extend((n as u16).to_be_bytes());
        font.extend(((power * 16) as u16).to_be_bytes());
        font.extend((power.trailing_zeros() as u16).to_be_bytes());
        font.extend(((n * 16 - power * 16) as u16).to_be_bytes());
        let mut offset = 12 + 16 * n;
        for (tag, bytes) in &tables {
            font.extend(tag);
            font.extend([0u8; 4]);
            font.extend((offset as u32).to_be_bytes());
            font.extend((bytes.len() as u32).to_be_bytes());
            offset += bytes.len().div_ceil(4) * 4;
        }
        for (_, bytes) in &tables {
            font.extend(bytes);
            font.extend(std::iter::repeat_n(0u8, bytes.len().wrapping_neg() % 4));
        }
        let font = Font::from_bytes(font).unwrap();
        for &size in &sizes {
            let mut sized = font.at_size(size).unwrap();
            for (ti, text) in texts.iter().enumerate() {
                let want = as_ints(&case["pillow"][size.to_string()][ti]);
                let b = sized.bbox(text).unwrap();
                let got = vec![b.left, b.top, b.right, b.bottom];
                if got != want {
                    failures.push(format!("{id} {text:?} at {size}: {got:?}, Pillow {want:?}"));
                }
            }
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// Autohinted faces with damaged tables (DIV-048), pinned to rusty_pptx's outcome: a
/// damaged table directory in three corpus fonts and in Mini.ttc.
#[test]
fn autohinted_damaged_tables_pending() {
    pending_for_t22c(
        "DIV-048",
        "
        t22d_directory_damage_autohinted_Carlito-Bold
        t22d_directory_damage_autohinted_DejaVuSans-BoldOblique
        t22d_directory_damage_autohinted_NotoSans-Regular
        t22d_directory_damage_autohinted_Mini
        ",
    );
}

/// Fonts with damaged head, hhea, loca, glyf and cmap tables, recorded by
/// scripts/gen_font_mutants.py, open or are refused as in Pillow and measure the same
/// text, or raise the same error.
#[test]
fn damaged_tables_match_pillow() {
    let mutants = Mutants::load("tests/corpus/font_tables_expected.json");
    let mut failures = Vec::new();
    for mutant in &mutants.entries {
        let id = mutant["id"].as_str().unwrap();
        let got = mutants.outcome(mutant_bytes(mutant));
        if got != mutant["pillow"] {
            failures.push(format!("{id}: getbbox {got}"));
        }
    }
    assert!(failures.is_empty(), "{failures:#?}");
}

/// Pillow 13.0.0 BASIC probe `scripts/probe_t30b_347.py`: Mini.ttc face 0 with its glyf record renamed or removed,
/// measured at 1, 12, and 33 pixels for A, ABC, and a space.
#[test]
fn renamed_and_removed_glyf_records_match_pillow() {
    let original = std::fs::read(repo().join("tests/corpus/mini/Mini.ttc")).unwrap();
    let expected = [
        [(0, 1, 1, 1), (0, 1, 3, 1), (0, 1, 0, 1)],
        [(0, 10, 8, 10), (0, 10, 22, 10), (0, 10, 4, 10)],
        [(0, 27, 23, 27), (0, 27, 61, 27), (0, 27, 10, 27)],
    ];
    for tag in [
        Some(*b"GLYF"),
        Some(*b"MAXP"),
        Some(*b"zzzz"),
        Some(*b"xxxx"),
        Some([0; 4]),
        None,
    ] {
        let mut bytes = original.clone();
        assert_eq!(&bytes[64..68], b"glyf");
        if let Some(tag) = tag {
            bytes[64..68].copy_from_slice(&tag);
        } else {
            bytes.copy_within(80..192, 64);
            bytes[24..26].copy_from_slice(&9u16.to_be_bytes());
        }
        let font = Font::from_bytes(bytes).unwrap();
        for (row, size) in [1, 12, 33].into_iter().enumerate() {
            let mut sized = font.at_size(size).unwrap();
            for (col, text) in ["A", "ABC", " "].into_iter().enumerate() {
                let b = sized.bbox(text).unwrap();
                assert_eq!(
                    (b.left, b.top, b.right, b.bottom),
                    expected[row][col],
                    "{tag:?} {size} {text:?}"
                );
            }
        }
    }
}

/// Pillow 13.0.0 probe: DejaVuSans with the program of `I` (gid 44, 46 bytes at 62102)
/// replaced by `SVTCA[y] PUSHB 0 SZPS PUSHB 1,253 MIAP[] PUSHB 2,64 MSIRP[] PUSHB 1 SZP1
/// PUSHB 2 SRP0 PUSHB 0 MDRP[]` and SVTCA padding. MSIRP into the twilight zone starts
/// the point's original position at rp0's (`Ins_MSIRP`), which MDRP then measures from.
#[test]
fn msirp_in_the_twilight_zone_starts_from_rp0() {
    let mut data = std::fs::read(repo().join("tests/corpus/fonts/DejaVuSans.ttf")).unwrap();
    let program = [
        0x00, 0xB0, 0, 0x16, 0xB1, 1, 253, 0x3E, 0xB1, 2, 64, 0x3A, 0xB0, 1, 0x14, 0xB0, 2, 0x10,
        0xB0, 0, 0xC0,
    ];
    data[62102..62102 + 46].fill(0);
    data[62102..62102 + program.len()].copy_from_slice(&program);
    let font = Font::from_bytes(data).unwrap();
    for (size, expected) in [
        (12, [(0, 3, 4, 12), (0, 3, 8, 12), (0, 3, 13, 12)]),
        (40, [(0, 8, 12, 38), (0, 8, 24, 38), (0, 8, 42, 38)]),
    ] {
        let mut sized = font.at_size(size).unwrap();
        for (text, want) in ["I", "II", "HI"].into_iter().zip(expected) {
            let b = sized.bbox(text).unwrap();
            assert_eq!(
                (b.left, b.top, b.right, b.bottom),
                want,
                "{size} px {text:?}"
            );
        }
    }
}

fn patched(path: &str, patches: &[(usize, &[u8])]) -> Vec<u8> {
    let mut data = std::fs::read(repo().join("tests/corpus/fonts").join(path)).unwrap();
    for (at, bytes) in patches {
        data[*at..*at + bytes.len()].copy_from_slice(bytes);
    }
    data
}

/// Pillow 13.0.0 probe, 0.005 s: DejaVuSans with the program of `w` (gid 90, 491 bytes at
/// 69734) replaced by a loop of 100 WCVTF and 60 RCVT per pass until the execution
/// budget, and the `cvt ` record length raised to 600,000. `getbbox("w")` at 12 px is
/// (0, 5, 10, 12); the time bound is generous, the quadratic replay took 30 s.
#[test]
fn wcvtf_loop_runs_in_linear_time() {
    let mut program = vec![0x40, 200];
    program.extend([1, 1].repeat(100));
    program.extend([0x70].repeat(100));
    program.extend([0x40, 60]);
    program.extend([2].repeat(60));
    program.extend([0x45, 0x21].repeat(60));
    let back = (-(program.len() as i32 + 3)) as u16;
    program.extend([0xB8, (back >> 8) as u8, back as u8, 0x1C]);
    program.resize(491, 0);
    let data = patched(
        "DejaVuSans.ttf",
        &[(69734, &program), (136, &600_000u32.to_be_bytes())],
    );
    let start = std::time::Instant::now();
    let font = Font::from_bytes(data).unwrap();
    let mut sized = font.at_size(12).unwrap();
    let got = |text, sized: &mut rusty_pptx_core::fonts::SizedFont| {
        let b = sized.bbox(text).unwrap();
        (b.left, b.top, b.right, b.bottom)
    };
    assert_eq!(got("w", &mut sized), (0, 5, 10, 12));
    assert_eq!(got("ww", &mut sized), (0, 5, 20, 12));
    assert!(
        start.elapsed() < std::time::Duration::from_secs(5),
        "{:?}",
        start.elapsed()
    );
}

/// Pillow 13.0.0 probe: DejaVuSans with the programs of `I` (gid 44) and `J` (gid 45)
/// replaced by ones that write the control value table and read the flags of the
/// phantom points `I` left. After any number of earlier loads, `I` is (0, 3, 4, 12),
/// `J` (-1, 0, 4, 15) and `IJ` (0, 0, 8, 15) at 12 px.
#[test]
fn phantom_flags_after_any_number_of_loads() {
    let mut i_program = [0u8; 46];
    i_program[..6].copy_from_slice(&[176, 5, 184, 7, 208, 112]);
    let mut j_program = [0u8; 66];
    j_program[..9].copy_from_slice(&[0, 177, 12, 64, 56, 177, 0, 5, 62]);
    let data = patched(
        "DejaVuSans.ttf",
        &[(62102, &i_program), (62174, &j_program)],
    );
    let font = Font::from_bytes(data).unwrap();
    for warm in [0, 32767, 32768, 40000] {
        let mut sized = font.at_size(12).unwrap();
        for _ in 0..warm {
            sized.bbox(" ").unwrap();
        }
        let mut got = |text| {
            let b = sized.bbox(text).unwrap();
            (b.left, b.top, b.right, b.bottom)
        };
        assert_eq!(got("I"), (0, 3, 4, 12), "after {warm} loads");
        assert_eq!(got("J"), (-1, 0, 4, 15), "after {warm} loads");
        assert_eq!(got("IJ"), (0, 0, 8, 15), "after {warm} loads");
    }
}

/// DejaVuSans with no `fpgm`, no `prep` and `maxSizeOfInstructions` 0 is an unhinted
/// TrueType font, which FreeType hints with its autohinter. Pillow 13.0.0 measures it
/// (`T` at 12 px is (0, 3, 7, 12)); rusty_pptx measures the same.
#[test]
fn unhinted_truetype_is_measured() {
    let zero = 0u32.to_be_bytes();
    let data = patched(
        "DejaVuSans.ttf",
        &[(152, &zero), (328, &zero), (678010, &[0, 0])],
    );
    let font = Font::from_bytes(data).unwrap();
    let mut sized = font.at_size(12).unwrap();
    let b = sized.bbox("T").unwrap();
    assert_eq!([b.left, b.top, b.right, b.bottom], [0, 3, 7, 12]);
}

/// DejaVuSans as the only face of a TrueType collection: a `ttcf` header of 16 bytes in
/// front of the file, every table offset moved by it.
fn collection(count: u32) -> Vec<u8> {
    let mut font = std::fs::read(repo().join("tests/corpus/fonts/DejaVuSans.ttf")).unwrap();
    let header = 12 + 4 * count as usize;
    let tables = u16::from_be_bytes([font[4], font[5]]) as usize;
    for k in 0..tables {
        let at = 12 + 16 * k + 8;
        let offset = u32::from_be_bytes(font[at..at + 4].try_into().unwrap()) + header as u32;
        font[at..at + 4].copy_from_slice(&offset.to_be_bytes());
    }
    let mut out = b"ttcf".to_vec();
    out.extend(0x0001_0000u32.to_be_bytes());
    out.extend(count.to_be_bytes());
    for _ in 0..count {
        out.extend((header as u32).to_be_bytes());
    }
    out.extend(font);
    out
}

/// Pillow 13.0.0 opens face 0 of a collection: `getbbox` of two texts at 12 and 33 px.
#[test]
fn collection_face_zero_matches_pillow() {
    let font = Font::from_bytes(collection(1)).unwrap();
    for (size, want) in [
        (12, [(-1, 2, 116, 15), (-1, 3, 14, 15)]),
        (33, [(-1, 5, 321, 38), (-1, 7, 40, 38)]),
    ] {
        let mut sized = font.at_size(size).unwrap();
        for (text, want) in ["Typography AV ąęś", "Ty"].into_iter().zip(want) {
            let b = sized.bbox(text).unwrap();
            assert_eq!(
                (b.left, b.top, b.right, b.bottom),
                want,
                "{size} px {text:?}"
            );
        }
    }
    assert!(Font::from_bytes(collection(2)).is_ok());
}

/// Pillow 13.0.0 errors for damaged collection headers.
#[test]
fn damaged_collection_headers_match_pillow() {
    let error = |data: Vec<u8>| Font::from_bytes(data).err().map(|e| e.to_string());
    let with = |at: usize, value: u32| {
        let mut data = collection(1);
        data[at..at + 4].copy_from_slice(&value.to_be_bytes());
        data
    };
    let len = collection(1).len() as u32;
    assert_eq!(error(with(8, 0)).as_deref(), Some("broken table"));
    for count in [0x7fff_ffff, 0xffff_ffff] {
        assert_eq!(
            error(with(8, count)).as_deref(),
            Some("array allocation size too large")
        );
    }
    for offset in [len + 5, len, 2] {
        assert_eq!(
            error(with(12, offset)).as_deref(),
            Some("unknown file format")
        );
    }
    assert_eq!(
        error(b"ttcf\0\x01\0\0".to_vec()).as_deref(),
        Some("invalid stream operation")
    );
    assert_eq!(
        error(b"ttcf\0\x01\0\0\0\0\0\x01".to_vec()).as_deref(),
        Some("array allocation size too large")
    );
}

/// PostScript-flavoured faces (`OTTO`), alone and as face 0 of a collection, measure as
/// Pillow 13.0.0 measures them at 12 px (`getbbox` of the three corpus texts). The fonts
/// are macOS system fonts and cannot be committed; the test checks them where they are.
#[test]
#[ignore = "needs the macOS system fonts LastResort.otf and AppleSDGothicNeo.ttc"]
fn cff_faces_match_pillow_where_present() {
    let texts = ["Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ", "Ty", "fí 😀 ט ǺǻĂă"];
    type Boxes = [(i64, i64, i64, i64); 3];
    let cases: [(&str, Boxes); 2] = [
        (
            "/System/Library/Fonts/LastResort.otf",
            [(0, 2, 468, 14), (0, 2, 26, 14), (0, 2, 143, 14)],
        ),
        (
            "/System/Library/Fonts/AppleSDGothicNeo.ttc",
            [(0, 0, 242, 13), (0, 2, 13, 13), (0, -2, 69, 12)],
        ),
    ];
    for (path, want) in cases {
        let Ok(font) = Font::open(Path::new(path)) else {
            assert!(
                !Path::new(path).exists(),
                "{path} is present but not measured"
            );
            continue;
        };
        let mut sized = font.at_size(12).unwrap();
        for (text, want) in texts.into_iter().zip(want) {
            let b = sized.bbox(text).unwrap();
            assert_eq!((b.left, b.top, b.right, b.bottom), want, "{path} {text:?}");
        }
    }
}

const MINI: &str = "tests/corpus/mini";

fn mini(name: &str) -> Font {
    Font::open(&repo().join(MINI).join(name)).unwrap()
}

/// The drawn fonts of tests/corpus/mini (scripts/make_mini_fonts.py): two PostScript faces (one
/// with stem hints, subroutines and a Private DICT), two CID-keyed ones (the second has a
/// Font DICT whose Private DICT is empty, which FreeType skips), a TrueType face and a
/// collection (face 0 is the TrueType one) measure as Pillow 13.0.0 does, `getbbox` of two
/// texts at 12 and 33 px.
#[test]
fn mini_fonts_match_pillow() {
    let boxes = [
        (
            "Mini-CFF.otf",
            [
                [(0, 1, 108, 13), (0, 1, 14, 13)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
        (
            "Mini-CFF-hinted.otf",
            [
                [(0, 1, 108, 13), (0, 1, 14, 13)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
        (
            "Mini-CID.otf",
            [
                [(0, 1, 108, 13), (0, 1, 14, 13)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
        (
            "Mini-CID-empty.otf",
            [
                [(0, 1, 108, 13), (0, 1, 14, 13)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
        (
            "Mini-TT.ttf",
            [
                [(0, 1, 101, 12), (0, 2, 13, 12)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
        (
            "Mini.ttc",
            [
                [(0, 1, 101, 12), (0, 2, 13, 12)],
                [(0, 3, 288, 34), (0, 3, 38, 34)],
            ],
        ),
    ];
    for (name, per_size) in boxes {
        let font = mini(name);
        for (size, want) in [12, 33].into_iter().zip(per_size) {
            let mut sized = font.at_size(size).unwrap();
            for (text, want) in ["Typography AV ąęś", "Ty"].into_iter().zip(want) {
                let b = sized.bbox(text).unwrap();
                assert_eq!(
                    (b.left, b.top, b.right, b.bottom),
                    want,
                    "{name} {size} px {text:?}"
                );
            }
        }
    }
}

type Row = Result<(i64, i64, i64, i64), &'static str>;

/// CID-keyed faces (two Font DICTs; one whose Font DICT has an empty Private DICT, which
/// FreeType skips), a CFF2 face with a variation store, and faces whose FontMatrix is not
/// the default (a Top DICT matrix with an offset; Font DICT matrices under a Top DICT matrix)
/// measure as Pillow 13.0.0 does: `getbbox` of two texts at 1, 12 and 33 px. At 1 px the
/// scaled matrix of a CID subfont rounds to 0 and FreeType refuses the glyph. Every value
/// below is from the probe scripts/probe_font_cff_faces.py, run on the oracle interpreter.
#[test]
fn cid_cff2_and_matrix_faces_match_pillow() {
    let plain: [[Row; 2]; 3] = [
        [Ok((0, 0, 14, 2)), Ok((0, 0, 2, 2))],
        [Ok((0, 1, 108, 13)), Ok((0, 1, 14, 13))],
        [Ok((0, 3, 288, 34)), Ok((0, 3, 38, 34))],
    ];
    let matrix: [[Row; 2]; 3] = [
        [Ok((0, 1, 1590, 468)), Ok((0, 1, 828, 468))],
        [Ok((0, 10, 10516, 479)), Ok((0, 10, 1398, 479))],
        [Ok((0, 27, 28419, 500)), Ok((0, 27, 3352, 500))],
    ];
    let cid_matrix: [[Row; 2]; 3] = [
        [Err("invalid size handle"), Err("invalid size handle")],
        [Ok((0, 9, 311, 11)), Ok((0, 9, 311, 11))],
        [Ok((0, 26, 315, 28)), Ok((0, 26, 311, 28))],
    ];
    let cases = [
        ("Mini-CID.otf", plain),
        ("Mini-CID-empty.otf", plain),
        ("Mini-CFF2.otf", plain),
        ("Mini-CFF-matrix.otf", matrix),
        ("Mini-CID-matrix.otf", cid_matrix),
    ];
    for (name, per_size) in cases {
        let font = mini(name);
        for (size, want) in [1, 12, 33].into_iter().zip(per_size) {
            let mut sized = font.at_size(size).unwrap();
            for (text, want) in ["Typography AV ąęś", "Ty"].into_iter().zip(want) {
                let got = sized
                    .bbox(text)
                    .map(|b| (b.left, b.top, b.right, b.bottom))
                    .map_err(|e| e.to_string());
                let want = want.map_err(str::to_owned);
                assert_eq!(got, want, "{name} {size} px {text:?}");
            }
        }
    }
}

/// A valid CFF face with an `sbix` strike at 20 ppem and a FontMatrix that moves its outlines
/// is measured at the other sizes with no metrics, and FreeType still applies the matrix and
/// its offset to the unscaled outline (`cff_slot_load`). Every value is from the probe
/// scripts/probe_font_cff_matrix_sbix.py, run on the oracle interpreter: `getbbox` of "A" and
/// "Ty" at 1, 12 and 33 px gives (0, -27, 11, 0) and (0, -27, 18, 0).
#[test]
fn cff_matrix_sbix_unscaled_matches_pillow() {
    let font = mini("Mini-CFF-matrix-sbix.otf");
    for size in [1, 12, 33] {
        let mut sized = font.at_size(size).unwrap();
        for (text, want) in [("A", (0, -27, 11, 0)), ("Ty", (0, -27, 18, 0))] {
            let b = sized.bbox(text).unwrap();
            assert_eq!(
                (b.left, b.top, b.right, b.bottom),
                want,
                "{size} px {text:?}"
            );
        }
    }
}

/// Pillow 13.0.0: a face with `sbix` strikes at 20 and 40 ppem opens at those sizes only
/// and raises OSError("invalid pixel size") at any other (FT_Match_Size).
#[test]
fn bitmap_faces_take_only_the_sizes_of_their_strikes() {
    let font = mini("Mini-sbix.ttf");
    for size in [20, 40] {
        assert!(font.at_size(size).is_ok(), "{size} px");
    }
    for size in [1, 12, 19, 21, 39, 41, 65535] {
        let error = font.at_size(size).err().map(|e| e.to_string());
        assert_eq!(error.as_deref(), Some("invalid pixel size"), "{size} px");
    }
}

/// What Pillow 13.0.0 gives for `getbbox` of each text at each size of each font of a lane
/// recorded by scripts/gen_font_bitmaps.py, an `OSError` where it raises one.
fn check_bitmap_lane(expected: &str, open: impl Fn(&str) -> Font) {
    let data: Value = serde_json::from_str(
        &std::fs::read_to_string(repo().join("tests/corpus").join(expected)).unwrap(),
    )
    .unwrap();
    let texts: Vec<&str> = data["texts"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t.as_str().unwrap())
        .collect();
    let mut failures = Vec::new();
    let mut cells = 0;
    for (name, sizes) in data["fonts"].as_object().unwrap() {
        let font = open(name);
        for (size, want) in sizes.as_object().unwrap() {
            let sized = font.at_size(size.parse().unwrap());
            let Some(row) = want.as_array() else {
                let got = sized.err().map(|e| format!("OSError: {e}"));
                if got.as_deref() != want.as_str() {
                    failures.push(format!("{name} {size} px: opened as {got:?}, want {want}"));
                }
                continue;
            };
            let Ok(mut sized) = sized else {
                failures.push(format!("{name} {size} px: refused, Pillow measures"));
                continue;
            };
            for (text, want) in texts.iter().zip(row) {
                cells += 1;
                let got = match sized.bbox(text) {
                    Ok(b) => serde_json::json!([b.left, b.top, b.right, b.bottom]),
                    Err(e) => Value::String(format!("OSError: {e}")),
                };
                if got != *want {
                    failures.push(format!("{name} {size} px {text:?}: {got}, Pillow {want}"));
                }
            }
        }
    }
    assert!(cells > 50, "{expected}: only {cells} cells");
    assert!(
        failures.is_empty(),
        "{} of {cells}: {failures:#?}",
        failures.len()
    );
}

/// Faces whose strikes FreeType uses at the size of a strike: `EBLC`/`EBDT` next to
/// outlines (five index subtable formats, six image formats, a damaged bitmap, glyphs
/// with none), `bloc`/`bdat` with no outlines (strike metrics, spaces from `hmtx`), and
/// `sbix` (images of different sizes, `dupe`, `flip`, glyphs with contours). Sizes
/// without a strike are measured from outlines, or refused where there are none.
#[test]
fn bitmap_strikes_match_pillow() {
    check_bitmap_lane("font_bitmaps_expected.json", mini);
}

/// `sbix` images that libpng reads, tolerates or refuses in different ways (Mini-png.ttf, a
/// glyph for each): chunk order and checksums, `PLTE`, `IDAT` split anywhere, the end of the
/// zlib stream, filter bytes, interlacing, an image beyond 0x7FFF.
#[test]
fn png_images_are_read_as_libpng_reads_them() {
    check_bitmap_lane("font_png_expected.json", mini);
}

/// A compound bitmap may name compound bitmaps: the images one glyph loads multiply with
/// depth, and FreeType, which limits only the depth, does not finish on a font built for it
/// (DIV-062). rusty_pptx stops at a budget of image loads and, where the face has outlines,
/// measures the glyph from its outline.
#[test]
fn compound_bitmap_fan_out_is_bounded() {
    let font = Font::open(&repo().join("tests/corpus/hang/Mini-dag100.ttf")).unwrap();
    let mut sized = font.at_size(12).unwrap();
    let started = std::time::Instant::now();
    let b = sized.bbox("A").unwrap();
    assert_eq!((b.left, b.top, b.right, b.bottom), (0, 1, 8, 10));
    let limit = if cfg!(debug_assertions) { 300 } else { 2 };
    assert!(
        started.elapsed().as_secs() < limit,
        "{:?}",
        started.elapsed()
    );
}

#[cfg(target_os = "macos")]
const TRUNCATED_TEXT: &str = "Typography ÀÉÎÕÜ Привет";

#[cfg(target_os = "macos")]
fn truncated_copy(tag: &str, keep: u64) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("rusty-pptx-shrunk-{}-{tag}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join(format!("DejaVuSans-{keep}.ttf"));
    std::fs::copy(repo().join("tests/corpus/fonts/DejaVuSans.ttf"), &path).unwrap();
    path
}

#[cfg(target_os = "macos")]
fn truncate(path: &Path, keep: u64) {
    let file = std::fs::OpenOptions::new().write(true).open(path).unwrap();
    file.set_len(keep).unwrap();
}

/// FreeType maps a font file MAP_PRIVATE, so Pillow on macOS keeps measuring an open font
/// whose file is truncated (scripts/probe_font_truncation.py recorded the values below). A
/// shared mapping ends the process with SIGBUS. On Linux a private mapping also faults past
/// the new end of file, in Pillow as here (DIV-063), so the test is macOS only.
#[cfg(target_os = "macos")]
#[test]
fn a_font_file_truncated_while_open_is_measured_as_pillow() {
    for keep in [0, 100, 300_000] {
        let path = truncated_copy("font", keep);
        let font = Font::open(&path).unwrap();
        let mut sized = font.at_size(12).unwrap();
        let b = sized.bbox("A").unwrap();
        assert_eq!((b.left, b.top, b.right, b.bottom), (0, 3, 9, 12));
        truncate(&path, keep);
        let b = sized.bbox(TRUNCATED_TEXT).unwrap();
        assert_eq!(
            (b.left, b.top, b.right, b.bottom),
            (-1, 1, 164, 15),
            "kept {keep} bytes"
        );
        let b = font.at_size(14).unwrap().bbox(TRUNCATED_TEXT).unwrap();
        assert_eq!((b.left, b.top, b.right, b.bottom), (-1, -1, 191, 16));
    }
}

/// The same through `rendered_size`, whose fonts are kept for the process: the size already
/// cached measures from the mapping, and a size not cached opens the shrunk file, which
/// Pillow refuses as an unknown format. Expected values come from a probe
/// of DejaVuSans.ttf on the oracle, `scripts/probe_font_truncation.py`.
#[cfg(target_os = "macos")]
#[test]
fn a_font_file_truncated_while_open_is_measured_as_pillow_rendered_size() {
    let mut cache = FontCache::default();
    for keep in [0, 100, 300_000] {
        let path = truncated_copy("rendered", keep);
        assert_eq!(
            cache.rendered_size(&path, "A", 12).unwrap(),
            (114_300, 114_300)
        );
        truncate(&path, keep);
        assert_eq!(
            cache.rendered_size(&path, TRUNCATED_TEXT, 12).unwrap(),
            (2_095_499, 177_800),
            "kept {keep} bytes"
        );
        let err = cache.rendered_size(&path, TRUNCATED_TEXT, 14).unwrap_err();
        assert_eq!(err.to_string(), "unknown file format");
    }
}

/// Pillow 13.0.0 opens a font by path with `FT_New_Face`, whose stream errors end, after the
/// Mac resource formats, in an unknown format at any size; the same bytes in memory give a
/// stream error until they are as long as a Mac header (128 bytes). Expected values come from a
/// probe of the truncated DejaVuSans.ttf on the oracle, `scripts/probe_font_truncated_open.py`.
#[test]
fn truncated_fonts_open_by_path_as_pillow() {
    let dejavu = std::fs::read(repo().join("tests/corpus/fonts/DejaVuSans.ttf")).unwrap();
    let dir = std::env::temp_dir().join(format!("rusty-pptx-truncated-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    for (len, in_memory) in [
        (3, "invalid stream operation"),
        (7, "invalid stream operation"),
        (60, "invalid stream operation"),
        (127, "invalid stream operation"),
        (128, "unknown file format"),
        (129, "unknown file format"),
        (5000, "unknown file format"),
    ] {
        let path = dir.join(format!("dv{len}.ttf"));
        std::fs::write(&path, &dejavu[..len]).unwrap();
        let by_path = Font::open(&path).err().map(|e| e.to_string());
        assert_eq!(
            by_path.as_deref(),
            Some("unknown file format"),
            "{len} bytes by path"
        );
        let from_memory = Font::from_bytes(dejavu[..len].to_vec())
            .err()
            .map(|e| e.to_string());
        assert_eq!(
            from_memory.as_deref(),
            Some(in_memory),
            "{len} bytes in memory"
        );
    }
    std::fs::remove_dir_all(&dir).unwrap();
    for (data, want) in [
        (b"not a font".to_vec(), "invalid stream operation"),
        (dejavu[..12].to_vec(), "invalid stream operation"),
        (
            dejavu[..12].iter().chain(&[0u8; 20]).copied().collect(),
            "invalid stream operation",
        ),
        (Vec::new(), "cannot open resource"),
    ] {
        let got = Font::from_bytes(data.clone()).err().map(|e| e.to_string());
        assert_eq!(got.as_deref(), Some(want), "{} bytes in memory", data.len());
    }
}

/// The macOS system fonts that carry strikes: Geneva, Monaco, Apple Myungjo, Cochin,
/// PT Sans, Courier New, Apple Color Emoji and NISC18030, face 0 of each.
#[test]
#[ignore = "needs the macOS system fonts of tests/corpus/font_system_bitmaps_expected.json"]
fn system_bitmap_faces_match_pillow() {
    check_bitmap_lane("font_system_bitmaps_expected.json", |path| {
        Font::open(Path::new(path)).unwrap_or_else(|e| panic!("{path}: {e}"))
    });
}
