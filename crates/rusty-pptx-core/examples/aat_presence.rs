//! Whether the autohinter's port of HarfBuzz's `morx`/`mort` sanitizer keeps a table, for
//! comparing with `hb_aat_layout_has_substitution` (scripts/aat_parity.py).
//!
//! Usage: `aat_presence <dir>`: each file holds a glyph count (u32, big endian), a kind
//! byte (0 for `morx`, 1 for `mort`) and the table; one line `name 0|1` per file.

fn main() {
    let dir = std::env::args().nth(1).expect("usage: aat_presence <dir>");
    let mut names: Vec<_> = std::fs::read_dir(&dir)
        .expect("read dir")
        .map(|e| e.expect("entry").path())
        .collect();
    names.sort();
    for path in names {
        let data = std::fs::read(&path).expect("read");
        let glyphs = u32::from_be_bytes(data[0..4].try_into().expect("count"));
        let table = &data[5..];
        let (morx, mort) = if data[4] == 0 {
            (Some(table), None)
        } else {
            (None, Some(table))
        };
        let kept = skrifa::outline::autohint::aat::has_substitution(morx, mort, 0, 0, glyphs);
        println!(
            "{} {}",
            path.file_name().expect("name").to_string_lossy(),
            u8::from(kept)
        );
    }
}
