use rusty_pptx_core::chart::xlsx::{Value, Workbook};
use rusty_pptx_core::opc::zipio::ZipArchive;
use rusty_pptx_core::{py, slide, xml::Document};

#[test]
fn production_paths_follow_minor_and_default_tables() {
    const KEY: &str = "RUSTY_PPTX_CK15_TEST_MINOR";
    if let Ok(minor) = std::env::var(KEY) {
        let minor: u8 = minor.parse().unwrap();
        py::set_python_minor(minor);
        let doc = Document::parse(
            br#"<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:timing/></p:sld>"#,
        )
        .unwrap();
        let message = slide::next_c_tn_id(&doc).unwrap_err().to_string();
        assert_eq!(
            message,
            if minor < 12 {
                "max() arg is an empty sequence"
            } else {
                "max() iterable argument is empty"
            }
        );
        let digit = '\u{11f51}';
        assert_eq!(py::parse_int(&digit.to_string()).is_some(), minor >= 12);
        assert_eq!(
            py::parse_float(&format!("{digit}.5")).is_some(),
            minor >= 12
        );

        let mut workbook = Workbook::new();
        workbook
            .write(0, 0, Value::Str("=\u{0345}FILTER(A1:A2)".into()), None)
            .unwrap();
        let bytes = workbook.into_xlsx().unwrap();
        let zip = ZipArchive::new(&bytes).unwrap();
        assert!(
            zip.entries()
                .iter()
                .any(|entry| entry.name == "xl/metadata.xml")
        );
        return;
    }
    for minor in [9, 10, 11, 12, 13, 14] {
        let output = std::process::Command::new(std::env::current_exe().unwrap())
            .args([
                "--exact",
                "production_paths_follow_minor_and_default_tables",
                "--nocapture",
            ])
            .env(KEY, minor.to_string())
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "minor {minor}: {}{}",
            String::from_utf8_lossy(&output.stdout),
            String::from_utf8_lossy(&output.stderr)
        );
    }
}
