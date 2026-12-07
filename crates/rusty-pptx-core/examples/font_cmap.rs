//! Prints, one JSON line per `*.ttf` file of a directory, the glyph index each code
//! point of the probe set maps to, for comparison with FreeType's `FT_Get_Char_Index`.
//!
//! Usage: `cargo run --release --example font_cmap -- <dir>`

use rusty_pptx_core::fonts::Font;
use serde_json::{Map, Value};

fn main() {
    let dir = std::env::args().nth(1).expect("usage: font_cmap <dir>");
    let mut files: Vec<_> = std::fs::read_dir(dir)
        .expect("read dir")
        .map(|entry| entry.expect("entry").path())
        .filter(|path| path.extension().is_some_and(|ext| ext == "ttf"))
        .collect();
    files.sort();
    let codes: Vec<u32> = (0..0x3000)
        .chain((0x3000..0x11_0000).step_by(7))
        .chain([0x1F600, 0x10FFFF, 0xFFFF, 0x10000])
        .collect();
    for path in files {
        let mut row = Map::new();
        row.insert(
            "file".into(),
            path.file_name().expect("name").to_string_lossy().into(),
        );
        match Font::open(&path) {
            Ok(font) => {
                let gids: Vec<Value> = codes.iter().map(|&c| font.glyph_index(c).into()).collect();
                row.insert("gids".into(), Value::Array(gids));
            }
            Err(e) => {
                row.insert("open".into(), e.to_string().into());
            }
        }
        println!("{}", Value::Object(row));
    }
}
