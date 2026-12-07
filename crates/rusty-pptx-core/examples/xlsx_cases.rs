//! Writes the Rust chart workbook for every case in `tests/fixtures/xlsx/cases.json`:
//! `<out>/<case>.xlsx`, or `<out>/<case>.error` holding `[exception name, message]`.
//!
//! Usage: `cargo run --example xlsx_cases -- <out-dir>`

#[path = "../tests/support/xlsx_cases.rs"]
mod cases;

fn main() {
    let out = std::path::PathBuf::from(
        std::env::args()
            .nth(1)
            .expect("usage: xlsx_cases <out-dir>"),
    );
    std::fs::create_dir_all(&out).expect("create out dir");
    let doc = cases::load();
    for case in doc["cases"].as_array().expect("cases") {
        let name = case["name"].as_str().expect("name");
        let Some(input) = case["input"].get("ok") else {
            continue;
        };
        match cases::blob(input) {
            Ok(blob) => std::fs::write(out.join(format!("{name}.xlsx")), blob),
            Err(e) => {
                let (kind, msg) = cases::py_error(&e);
                std::fs::write(
                    out.join(format!("{name}.error")),
                    serde_json::to_string(&[kind, msg]).expect("json"),
                )
            }
        }
        .expect("write case output");
    }
}
