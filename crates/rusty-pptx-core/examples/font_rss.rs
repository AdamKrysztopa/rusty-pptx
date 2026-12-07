//! The font workload `tests/test_font_rss.py` measures peak RSS on: every font at every
//! size, `getbbox` on every string and `_rendered_size` (process-cached) on the first
//! `rendered` of them; then one long text measured `calls` times with `_rendered_size`
//! at each of a few sizes, which loads more than 65,536 glyphs per size.
//!
//! Usage: `cargo run --release --example font_rss -- <workload.json>`

use std::collections::HashMap;
use std::collections::hash_map::Entry;
use std::ffi::OsString;
use std::path::Path;

use rusty_pptx_core::fonts::{Font, FontError, SizedFont};
use serde_json::Value;

#[derive(PartialEq, Eq)]
struct Stamp {
    len: u64,
    modified: Option<std::time::SystemTime>,
    #[cfg(unix)]
    identity: (u64, u64),
}

impl Stamp {
    fn of(path: &Path) -> std::io::Result<Stamp> {
        let meta = std::fs::metadata(path)?;
        #[cfg(unix)]
        let identity = {
            use std::os::unix::fs::MetadataExt;
            (meta.dev(), meta.ino())
        };
        Ok(Stamp {
            len: meta.len(),
            modified: meta.modified().ok(),
            #[cfg(unix)]
            identity,
        })
    }
}

#[derive(Default)]
struct FontCache {
    files: HashMap<OsString, (Stamp, Font)>,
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
                let stamp = Stamp::of(path)?;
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

fn main() {
    let path = std::env::args()
        .nth(1)
        .expect("usage: font_rss <workload.json>");
    let work: Value = serde_json::from_str(&std::fs::read_to_string(path).expect("read workload"))
        .expect("workload json");
    let strings: Vec<&str> = work["strings"]
        .as_array()
        .expect("strings")
        .iter()
        .map(|s| s.as_str().expect("string"))
        .collect();
    let sizes: Vec<u32> = work["sizes"]
        .as_array()
        .expect("sizes")
        .iter()
        .map(|s| s.as_u64().expect("size") as u32)
        .collect();
    let rendered = work["rendered"].as_u64().expect("rendered") as usize;
    let mut cache = FontCache::default();
    let mut checks = 0usize;
    for font_path in work["fonts"].as_array().expect("fonts") {
        let font_path = Path::new(font_path.as_str().expect("font path"));
        let font = Font::open(font_path).expect("open font");
        for &size in &sizes {
            let mut sized = font.at_size(size).expect("size");
            for (i, text) in strings.iter().enumerate() {
                sized.bbox(text).expect("bbox");
                checks += 1;
                if i < rendered {
                    cache
                        .rendered_size(font_path, text, size)
                        .expect("rendered size");
                    checks += 1;
                }
            }
        }
    }
    let repeat = &work["repeat"];
    let text = repeat["text"].as_str().expect("repeat text");
    let calls = repeat["calls"].as_u64().expect("repeat calls");
    for font_path in work["fonts"].as_array().expect("fonts") {
        let font_path = Path::new(font_path.as_str().expect("font path"));
        for size in repeat["sizes"].as_array().expect("repeat sizes") {
            for _ in 0..calls {
                cache
                    .rendered_size(font_path, text, size.as_u64().expect("size") as u32)
                    .expect("rendered size");
                checks += 1;
            }
        }
    }
    println!("CHECKS {checks}");
}
