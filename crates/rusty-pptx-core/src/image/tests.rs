use std::path::{Path, PathBuf};

use proptest::prelude::*;
use serde_json::Value;

use super::*;

fn repo() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../..")
}

fn unhex(s: &str) -> Vec<u8> {
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).unwrap())
        .collect()
}

fn expected() -> Value {
    let text = std::fs::read_to_string(repo().join("tests/corpus/image_expected.json"))
        .expect("tests/corpus/image_expected.json (run scripts/gen_image_expected.py)");
    serde_json::from_str(&text).unwrap()
}

fn blob_of(case: &Value) -> Vec<u8> {
    match case["hex"].as_str() {
        Some(hex) => unhex(hex),
        None => std::fs::read(repo().join(case["path"].as_str().unwrap())).unwrap(),
    }
}

fn outcome<T: PartialEq + std::fmt::Debug>(
    expect: &Value,
    got: Result<T, ImageError>,
    ok: impl Fn(&Value) -> T,
    what: &str,
) -> Option<String> {
    if let Some(v) = expect.get("ok") {
        return match got {
            Ok(g) if g == ok(v) => None,
            other => Some(format!("{what}: expected ok {v}, got {other:?}")),
        };
    }
    let err = &expect["error"];
    let want = err["type"].as_str().unwrap();
    match got {
        Ok(g) => Some(format!("{what}: expected {want}, got Ok({g:?})")),
        Err(e) if e.exception() != want => Some(format!("{what}: expected {want}, got {e:?}")),
        Err(e) => {
            let msg = err["message"].as_str().unwrap();
            let loose = msg.starts_with("invalid literal for int()")
                || msg.starts_with("could not convert string to float")
                || msg.starts_with("cannot identify image file");
            (!loose && e.message() != msg)
                .then(|| format!("{what}: message {msg:?} vs {:?}", e.message()))
        }
    }
}

fn type_name(v: &DpiValue) -> Value {
    match v {
        DpiValue::Int(_) => "int".into(),
        DpiValue::Float(_) => "float".into(),
        DpiValue::Rational(..) => "IFDRational".into(),
        DpiValue::Str(_) => "str".into(),
        DpiValue::Bytes(_) => "bytes".into(),
        DpiValue::Tuple(t) => Value::Array(t.iter().map(type_name).collect()),
    }
}

fn value_repr(v: &DpiValue) -> String {
    match v {
        DpiValue::Int(i) => i.to_string(),
        DpiValue::Float(_) | DpiValue::Rational(..) => crate::py::py_float_str(v.float().unwrap()),
        DpiValue::Str(s) => crate::py::repr_str(s),
        DpiValue::Bytes(b) => format!("{b:?}"),
        DpiValue::Tuple(t) => {
            let items: Vec<String> = t.iter().map(value_repr).collect();
            if items.len() == 1 {
                format!("({},)", items[0])
            } else {
                format!("({})", items.join(", "))
            }
        }
    }
}

fn raw_types(dpi: &RawDpi) -> Value {
    match dpi {
        RawDpi::Missing => "NoneType".into(),
        RawDpi::Single(v) => type_name(v),
        RawDpi::Pair(a, b) => Value::Array(vec![type_name(a), type_name(b)]),
    }
}

fn raw_repr(dpi: &RawDpi) -> String {
    match dpi {
        RawDpi::Missing => "None".to_owned(),
        RawDpi::Single(v) => value_repr(v),
        RawDpi::Pair(a, b) => format!("({}, {})", value_repr(a), value_repr(b)),
    }
}

fn check(case: &Value) -> Vec<String> {
    let blob = blob_of(case);
    let filename = case["filename"].as_str().map(str::to_owned);
    let image = Image::from_blob(blob, filename.clone());
    let mut bad = Vec::new();
    if image.filename() != filename.as_deref() {
        bad.push("filename".to_owned());
    }
    let exact = case["compare"] == "exact";
    if case["compare"] == "none" {
        return bad;
    }
    let probe = image.probe();
    if let Some(err) = case.get("open_error") {
        if exact {
            match probe {
                Err(e) if e.exception() == err["type"] => {
                    bad.extend(outcome(
                        &serde_json::json!({ "error": err }),
                        Err::<(), _>(e.clone()),
                        |_| (),
                        "open",
                    ));
                }
                other => bad.push(format!("open: expected {err}, got {other:?}")),
            }
        }
        return bad;
    }
    let Ok(p) = probe else {
        bad.push(format!("open: expected {}, got {probe:?}", case["format"]));
        return bad;
    };
    if p.format != case["format"].as_str().unwrap() {
        bad.push(format!("format: {} vs {}", case["format"], p.format));
    }
    if !exact {
        return bad;
    }
    let size = case["size"].as_array().unwrap();
    let side = |v: &Value| match v.as_i64() {
        Some(i) => Px::Int(i),
        None => Px::Float(v.as_f64().unwrap()),
    };
    if [p.size.0, p.size.1] != [side(&size[0]), side(&size[1])] {
        bad.push(format!("size: {size:?} vs {:?}", p.size));
    }
    if p.bomb_warning != case["bomb_warning"].as_bool().unwrap() {
        bad.push("bomb_warning".to_owned());
    }
    if case["raw_dpi_types"] != raw_types(&p.dpi) {
        bad.push(format!(
            "raw dpi types: {} vs {}",
            case["raw_dpi_types"],
            raw_types(&p.dpi)
        ));
    }
    if case["raw_dpi"] != raw_repr(&p.dpi) {
        bad.push(format!(
            "raw dpi: {} vs {}",
            case["raw_dpi"],
            raw_repr(&p.dpi)
        ));
    }
    let text = |v: &Value| v.as_str().unwrap().to_owned();
    bad.extend(outcome(
        &case["ext"],
        image.ext().map(str::to_owned),
        text,
        "ext",
    ));
    bad.extend(outcome(
        &case["content_type"],
        image.content_type().map(str::to_owned),
        text,
        "content_type",
    ));
    let pair = |v: &Value| (v[0].as_u64().unwrap() as u32, v[1].as_u64().unwrap() as u32);
    bad.extend(outcome(&case["dpi"], image.dpi(), pair, "dpi"));
    bad
}

#[test]
fn probe_matches_pillow() {
    let doc = expected();
    assert_eq!(doc["pillow"], "13.0.0");
    assert_eq!(doc["python_pptx"], "1.0.2");
    let cases = doc["cases"].as_array().unwrap();
    assert!(cases.len() > 1000);
    let mut failures = Vec::new();
    let mut exact = 0;
    for case in cases {
        exact += usize::from(case["compare"] == "exact");
        let bad = check(case);
        if !bad.is_empty() {
            failures.push(format!(
                "{} [{}]: {}",
                case["id"],
                case["group"],
                bad.join("; ")
            ));
        }
    }
    assert!(exact > 800);
    assert!(
        failures.is_empty(),
        "{} of {} cases differ from Pillow; first ones:\n{}",
        failures.len(),
        cases.len(),
        failures
            .iter()
            .take(40)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

/// `IMAGE_EXPECTED=/path/extended.json cargo test -- --ignored`, from `gen_image_expected.py --extended`.
#[test]
#[ignore = "needs IMAGE_EXPECTED from gen_image_expected.py --extended"]
fn probe_matches_pillow_extended() {
    let path = std::env::var("IMAGE_EXPECTED").expect("IMAGE_EXPECTED");
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let cases = doc["cases"].as_array().unwrap();
    let failures: Vec<String> = cases
        .iter()
        .filter_map(|case| {
            let bad = check(case);
            (!bad.is_empty())
                .then(|| format!("{} [{}]: {}", case["id"], case["group"], bad.join("; ")))
        })
        .collect();
    assert!(
        failures.is_empty(),
        "{} of {} cases differ from Pillow; first ones:\n{}",
        failures.len(),
        cases.len(),
        failures
            .iter()
            .take(40)
            .cloned()
            .collect::<Vec<_>>()
            .join("\n")
    );
}

fn describe(result: Result<&Probe, &ImageError>) -> String {
    match result {
        Ok(p) => format!("Ok:{}:{}x{}", p.format, p.size.0, p.size.1),
        Err(ImageError::Unidentified) => "Unidentified".to_owned(),
        Err(e) => format!("Raised:{}:{}", e.exception(), e.message()),
    }
}

/// DIV-030: WEBP, AVIF and ICO depend on code that is not ported; these corrupt files are the pinned
/// differences. The test fails when the approximation changes, so the register entry gets revisited.
#[test]
fn div_030_decoder_backed_formats_are_approximate() {
    let text = std::fs::read_to_string(repo().join("tests/corpus/image_divergences.json")).unwrap();
    let doc: Value = serde_json::from_str(&text).unwrap();
    for case in doc["cases"].as_array().unwrap() {
        let image = Image::from_blob(unhex(case["hex"].as_str().unwrap()), None);
        assert_eq!(
            describe(image.probe()),
            case["rust"].as_str().unwrap(),
            "{}",
            case["id"]
        );
        let pillow = &case["pillow"];
        let differs = pillow.get("type").is_some_and(|t| {
            image
                .probe()
                .err()
                .is_none_or(|e| e.exception() != t.as_str().unwrap())
        });
        let fails_where_pillow_opens = pillow.get("format").is_some() && image.probe().is_err();
        assert!(
            differs || fails_where_pillow_opens,
            "{} no longer differs from Pillow",
            case["id"]
        );
    }
}

fn expected_case(id: &str) -> Value {
    expected()["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == id)
        .unwrap_or_else(|| panic!("{id}"))
        .clone()
}

/// Pillow 13.0.0 probe for the 3.5*2 header: scripts/gen_image_expected.py.
#[test]
fn an_im_fractional_size_is_reported_as_pillow_reads_it() {
    let case = expected_case("im-size-float");
    assert_eq!(case["size"], serde_json::json!([3.5, 2]));
    let image = Image::from_blob(blob_of(&case), None);
    assert_eq!(image.size().unwrap(), (Px::Float(3.5), Px::Int(2)));
    assert_eq!(image.ext().unwrap_err().exception(), "ValueError");
}

#[test]
fn valid_decoder_backed_files_report_size_and_unsupported_ext() {
    for (id, format) in [
        ("ico-ico-RGBA", "ICO"),
        ("webp-webp-RGB", "WEBP"),
        ("webp-lossless", "WEBP"),
        ("webp-anim", "WEBP"),
        ("avif-avif-RGB", "AVIF"),
        ("avif-trailing-3", "AVIF"),
        ("avif-trailing-junk", "AVIF"),
        ("avif-trailing-box", "AVIF"),
        ("avif-trailing-7", "AVIF"),
        ("avif-no-mdat-big-box", "AVIF"),
        ("avif-mdat-first-big-box", "AVIF"),
        ("avif-truncated-mdat", "AVIF"),
        ("avif-free-box-before-mdat", "AVIF"),
    ] {
        let case = expected_case(id);
        assert_eq!(case["format"], format, "{id}");
        let image = Image::from_blob(blob_of(&case), None);
        let want = &case["size"];
        assert_eq!(
            image.size().unwrap(),
            (
                Px::Int(want[0].as_i64().unwrap()),
                Px::Int(want[1].as_i64().unwrap()),
            ),
            "{id}"
        );
        let err = image.ext().unwrap_err();
        assert_eq!(err.exception(), "ValueError", "{id}");
        assert_eq!(
            err.message(),
            case["ext"]["error"]["message"].as_str().unwrap(),
            "{id}"
        );
    }
}

#[test]
fn python_int_digit_limit_is_a_value_error() {
    let mut blob = b"P7 332\n#c\n".to_vec();
    blob.extend(std::iter::repeat_n(b'9', 4301));
    blob.extend_from_slice(b" 2 255\n");
    let err = probe(&blob).unwrap_err();
    assert_eq!(err.exception(), "ValueError");
    assert!(
        err.message().starts_with("Exceeds the limit (4300 digits)"),
        "{err}"
    );
    let case = expected_case("xvthumb-4301-digits");
    assert_eq!(
        case["open_error"]["message"].as_str().unwrap(),
        err.message()
    );
}

#[test]
fn probe_rejects_garbage() {
    for blob in [
        &b""[..],
        b"not an image",
        &[0u8; 1024],
        &[0xFF; 50],
        b"hello world\nhello world\n",
    ] {
        assert_eq!(probe(blob), Err(ImageError::Unidentified), "{blob:?}");
        let image = Image::from_blob(blob.to_vec(), None);
        assert_eq!(image.ext().unwrap_err(), ImageError::Unidentified);
        assert_eq!(image.size().unwrap_err(), ImageError::Unidentified);
    }
}

#[test]
fn unsupported_format_is_a_value_error_only_from_ext() {
    let doc = expected();
    let case = doc["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["id"] == "webp-webp-RGB")
        .unwrap();
    let image = Image::from_blob(blob_of(case), None);
    assert_eq!(image.probe().unwrap().format, "WEBP");
    let err = image.ext().unwrap_err();
    assert_eq!(err.exception(), "ValueError");
    assert_eq!(
        err.message(),
        "unsupported image format, expected one of: dict_keys(['BMP', 'GIF', 'JPEG', 'PNG', 'TIFF', 'WMF']), got 'WEBP'"
    );
    assert_eq!(image.content_type().unwrap_err(), err);
}

#[test]
fn file_name_comes_from_the_path_only() {
    let path = repo().join("features/steps/test_files/python-powered.png");
    let from_path = Image::from_path(path.to_str().unwrap()).unwrap();
    assert_eq!(from_path.filename(), Some("python-powered.png"));
    let from_stream = Image::from_reader(std::fs::File::open(&path).unwrap()).unwrap();
    assert_eq!(from_stream.filename(), None);
    assert_eq!(from_path.blob(), from_stream.blob());
    assert_eq!(from_path.ext().unwrap(), "png");
}

#[test]
fn dpi_rounds_half_to_even_and_bounds_to_72() {
    assert_eq!(int_dpi(&DpiValue::Float(72.5)).unwrap(), 72);
    assert_eq!(int_dpi(&DpiValue::Float(73.5)).unwrap(), 74);
    assert_eq!(int_dpi(&DpiValue::Float(0.4)).unwrap(), 72);
    assert_eq!(int_dpi(&DpiValue::Float(2048.4)).unwrap(), 2048);
    assert_eq!(int_dpi(&DpiValue::Float(2048.6)).unwrap(), 72);
    assert_eq!(int_dpi(&DpiValue::Float(f64::NAN)).unwrap(), 72);
    assert_eq!(int_dpi(&DpiValue::Tuple(vec![])).unwrap(), 72);
    assert_eq!(int_dpi(&DpiValue::Str("96".into())).unwrap(), 96);
    assert_eq!(int_dpi(&DpiValue::Rational(1, 0)).unwrap(), 72);
    assert_eq!(
        int_dpi(&DpiValue::Float(f64::INFINITY))
            .unwrap_err()
            .exception(),
        "OverflowError"
    );
}

proptest! {
    #![proptest_config(ProptestConfig::with_cases(
        std::env::var("PROPTEST_CASES").ok().and_then(|v| v.parse().ok()).unwrap_or(2000),
    ))]

    #[test]
    fn random_bytes_never_panic(bytes in proptest::collection::vec(any::<u8>(), 0..600)) {
        let _ = probe(&bytes);
    }

    #[test]
    fn signature_prefixed_bytes_never_panic(
        pick in 0usize..28,
        tail in proptest::collection::vec(any::<u8>(), 0..400),
    ) {
        let magics: [&[u8]; 28] = [
            b"BM", b"GIF89a", b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"II*\0", b"MM\0*", b"II+\0\x08\0\0\0",
            b"\xd7\xcd\xc6\x9a\0\0", b"\x01\0\0\0", b"P6\n", b"Pf\n", b"\x0a\x05", b"DDS ", b"qoif",
            b"#define", b"/* XPM */", b"8BPS", b"RIFF\0\0\0\0WEBPVP8 ",
            b"%!PS", b"\xc5\xd0\xd3\xc6", b"\0\0\0\x10ftypavif\0\0\0\0",
            b"\0\0\0\x0cjP  \r\n\x87\n", b"SIMPLE  =", b"icns", b"\0\0\0\0\x11\xaf",
            b"\0\0\x01\0", b"Imagepix", b"P7 332\n",
        ];
        let mut bytes = magics[pick].to_vec();
        bytes.extend(tail);
        let _ = probe(&bytes);
        let _ = Image::from_blob(bytes, None).dpi();
    }

    #[test]
    fn structured_plugins_never_panic(
        eps_lines in proptest::collection::vec(
            prop_oneof![
                Just(b"%%BoundingBox: 0 0 10 10\n".to_vec()),
                Just(b"%%EndComments\n".to_vec()),
                Just(b"%%BeginBinary: 0\n".to_vec()),
                Just(b"%ImageData: 1 2 3 4\n".to_vec()),
                Just(b"%%\n".to_vec()),
                Just(b"%\n".to_vec()),
                Just(b"x\n".to_vec()),
                proptest::collection::vec(any::<u8>(), 0..40),
            ],
            1..12,
        ),
        box_size in any::<u64>(),
        spider_floats in proptest::collection::vec(any::<f32>(), 27..=27),
        jp2_tail in proptest::collection::vec(any::<u8>(), 0..120),
    ) {
        // EPS line grammar
        let mut eps = b"%!PS-Adobe-3.0\n".to_vec();
        for line in eps_lines {
            eps.extend(line);
        }
        let _ = probe(&eps);

        // ISO BMFF / AVIF box with arbitrary 64-bit largesize
        let mut avif = Vec::with_capacity(48);
        avif.extend_from_slice(&16u32.to_be_bytes());
        avif.extend_from_slice(b"ftyp");
        avif.extend_from_slice(b"avif");
        avif.extend_from_slice(&0u32.to_be_bytes());
        avif.extend_from_slice(&1u32.to_be_bytes());
        avif.extend_from_slice(b"meta");
        avif.extend_from_slice(&box_size.to_be_bytes());
        avif.extend_from_slice(&[0u8; 16]);
        let _ = probe(&avif);

        // SPIDER 27-float header
        let mut spider = Vec::with_capacity(27 * 4);
        for f in spider_floats {
            spider.extend_from_slice(&f.to_be_bytes());
        }
        let _ = probe(&spider);

        // JP2 boxes
        let mut jp2 = b"\0\0\0\x0cjP  \r\n\x87\n\0\0\0\x14ftypjp2 \0\0\0\0jp2 ".to_vec();
        jp2.extend(jp2_tail);
        let _ = probe(&jp2);
    }
}

#[test]
fn pinned_r1_r2_r3_inputs_never_panic() {
    // p30-R1 (EPS buffer reuse short line)
    let _ =
        probe(b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n%%EndComments\n\n%%BeginBinary:0\n%%\n");
    let _ = probe(b"%!PS-Adobe-3.0\n%%BoundingBox: 0 0 10 10\n%ImageData: 1 2 3 4\nx\n\n%\n");
    // p30-R2 (AVIF 64-bit largesize overflow)
    let mut avif = Vec::new();
    avif.extend_from_slice(&16u32.to_be_bytes());
    avif.extend_from_slice(b"ftyp");
    avif.extend_from_slice(b"avif");
    avif.extend_from_slice(&0u32.to_be_bytes());
    avif.extend_from_slice(&1u32.to_be_bytes());
    avif.extend_from_slice(b"meta");
    avif.extend_from_slice(&(u64::MAX - 15).to_be_bytes());
    avif.extend_from_slice(&[0u8; 16]);
    assert!(matches!(probe(&avif), Err(ImageError::Unidentified)));
    // p30-R3 (SPIDER large float header)
    for (labrec, lenbyt, labbyt) in [
        (
            2.0f32.powi(100),
            (1u32 << 28) as f32 + 32.0,
            2.0f32.powi(105),
        ),
        (2.9e38, 1.0, 3.0e38),
    ] {
        let mut h = [0.0f32; 27];
        h[0] = 1.0;
        h[1] = 10.0;
        h[4] = 1.0;
        h[11] = 10.0;
        h[12] = labrec;
        h[21] = labbyt;
        h[22] = lenbyt;
        let bytes: Vec<u8> = h.iter().flat_map(|f| f.to_be_bytes()).collect();
        assert!(matches!(probe(&bytes), Err(ImageError::Unidentified)));
    }
}
