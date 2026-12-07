//! Prints, one JSON line per `*.ttf` file of a directory, what `getbbox` gives at each
//! probe size for each probe text, in the shape `scripts/font_discovery.py` compares
//! with Pillow.
//!
//! Usage: `cargo run --release --example font_outcomes -- <dir>`; the environment variable
//! `SIZES` (comma separated) and `TEXTS` (a JSON file holding an array of strings) replace
//! the probe sizes and texts.

use rusty_pptx_core::fonts::Font;
use serde_json::{Map, Value, json};

const SIZES: [u32; 7] = [1, 5, 9, 12, 18, 33, 72];
const TEXTS: [&str; 4] = [
    "Typography AV ąęś Ωμέγα Привет ÀÉÎÕÜ",
    "Ty",
    "f\u{ed} 😀 ט ǺǻĂă",
    "",
];

fn sizes() -> Vec<u32> {
    match std::env::var("SIZES") {
        Ok(list) => list.split(',').map(|s| s.parse().expect("size")).collect(),
        Err(_) => SIZES.to_vec(),
    }
}

fn texts() -> Vec<String> {
    match std::env::var("TEXTS") {
        Ok(path) => serde_json::from_str(&std::fs::read_to_string(path).expect("texts"))
            .expect("a JSON array of strings"),
        Err(_) => TEXTS.iter().map(|t| (*t).to_owned()).collect(),
    }
}

fn outcomes(data: Vec<u8>) -> Map<String, Value> {
    let mut row = Map::new();
    let font = match Font::from_bytes(data) {
        Ok(font) => font,
        Err(e) => {
            row.insert("open".into(), format!("OSError: {e}").into());
            return row;
        }
    };
    let texts = texts();
    for size in sizes() {
        match font.at_size(size) {
            Err(e) if e.to_string() == "invalid pixel size" => {
                row.insert(size.to_string(), format!("OSError: {e}").into());
            }
            Err(e) => {
                row.insert("open".into(), format!("OSError: {e}").into());
                return row;
            }
            Ok(mut sized) => {
                let cells: Vec<Value> = texts
                    .iter()
                    .map(|text| match sized.bbox(text) {
                        Ok(b) => json!([b.left, b.top, b.right, b.bottom]),
                        Err(e) => format!("ERR OSError: {e}").into(),
                    })
                    .collect();
                row.insert(size.to_string(), Value::Array(cells));
            }
        }
    }
    row
}

fn main() {
    let dir = std::env::args().nth(1).expect("usage: font_outcomes <dir>");
    let mut files: Vec<_> = std::fs::read_dir(dir)
        .expect("read dir")
        .map(|entry| entry.expect("entry").path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "ttf"))
        .collect();
    files.sort();
    for path in files {
        let data = std::fs::read(&path).expect("read font");
        let mut row = Map::new();
        row.insert(
            "file".into(),
            path.file_name().expect("name").to_string_lossy().into(),
        );
        match std::panic::catch_unwind(|| outcomes(data)) {
            Ok(outcome) => row.extend(outcome),
            Err(_) => {
                row.insert("panic".into(), true.into());
            }
        }
        println!("{}", Value::Object(row));
    }
}
