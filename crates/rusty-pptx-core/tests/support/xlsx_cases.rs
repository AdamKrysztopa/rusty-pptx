//! Loads `tests/fixtures/xlsx/cases.json` (written by `scripts/gen_xlsx_expected.py`)
//! into chart-workbook writer inputs, and reads `.xlsx` members back.

#![allow(dead_code)]

use std::collections::BTreeMap;
use std::path::PathBuf;

use flate2::{Decompress, FlushDecompress};
use rusty_pptx_core::chart::xlsx::{
    CategoriesInput, CategoryChartInput, CategorySeriesInput, Layout, NumFormat, SeriesPos, Value,
    Workbook, XyChartInput, XySeriesInput, bubble_workbook, category_workbook, xy_workbook,
};
use rusty_pptx_core::error::Error;
use serde_json::Value as J;

pub fn fixtures() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../tests/fixtures/xlsx")
}

pub fn load() -> J {
    let text = std::fs::read_to_string(fixtures().join("cases.json")).expect("cases.json");
    serde_json::from_str(&text).expect("cases.json parses")
}

fn error(kind: &str, msg: &str) -> Error {
    let msg = msg.to_owned();
    match kind {
        "Type" | "TypeError" => Error::Type(msg),
        "Value" | "ValueError" => Error::Value(msg),
        "Index" | "IndexError" => Error::Index(msg),
        other => panic!("unmapped error kind {other}"),
    }
}

/// `(Python exception name, message)` for a core error.
pub fn py_error(e: &Error) -> (String, String) {
    let kind = match e {
        Error::Type(_) => "TypeError",
        Error::Value(_) => "ValueError",
        Error::Index(_) => "IndexError",
        other => panic!("unexpected error {other:?}"),
    };
    (kind.to_owned(), e.to_string())
}

fn ints(v: &J) -> Vec<i64> {
    v.as_array()
        .expect("array")
        .iter()
        .map(|x| x.as_i64().expect("int"))
        .collect()
}

pub fn value(v: &J) -> Value {
    let p = ints;
    match v["t"].as_str().expect("tag") {
        "blank" => Value::Blank,
        "bool" => Value::Bool(v["v"].as_bool().expect("bool")),
        "num" => Value::Number(match &v["v"] {
            J::String(s) => match s.as_str() {
                "nan" => f64::NAN,
                "inf" => f64::INFINITY,
                "-inf" => f64::NEG_INFINITY,
                other => panic!("{other}"),
            },
            n => n.as_f64().expect("number"),
        }),
        "decimal" => Value::Decimal {
            negative: v["neg"].as_bool().expect("neg"),
            digits: v["digits"].as_str().expect("digits").to_owned(),
            exponent: v["exp"].as_i64().expect("exp"),
        },
        "str" => Value::Str(v["v"].as_str().expect("str").to_owned()),
        "date" => {
            let d = p(&v["v"]);
            Value::Date {
                year: d[0] as i32,
                month: d[1] as u32,
                day: d[2] as u32,
            }
        }
        "datetime" => {
            let d = p(&v["v"]);
            Value::DateTime {
                year: d[0] as i32,
                month: d[1] as u32,
                day: d[2] as u32,
                hour: d[3] as u32,
                minute: d[4] as u32,
                second: d[5] as u32,
                microsecond: d[6] as u32,
            }
        }
        "time" => {
            let d = p(&v["v"]);
            Value::Time {
                hour: d[0] as u32,
                minute: d[1] as u32,
                second: d[2] as u32,
                microsecond: d[3] as u32,
            }
        }
        "timedelta" => {
            let d = p(&v["v"]);
            Value::TimeDelta {
                days: d[0],
                seconds: d[1],
                microseconds: d[2],
            }
        }
        "fail" => Value::Fail(error(
            v["kind"].as_str().expect("kind"),
            v["msg"].as_str().expect("msg"),
        )),
        "dtfail" => Value::DateTimeFail(error(
            v["kind"].as_str().expect("kind"),
            v["msg"].as_str().expect("msg"),
        )),
        other => panic!("unknown value tag {other}"),
    }
}

fn values(v: &J) -> Vec<Value> {
    v.as_array().expect("values").iter().map(value).collect()
}

pub fn num_format(v: &J) -> NumFormat {
    let key = || v["key"].as_str().expect("key").to_owned();
    match v["t"].as_str().expect("tag") {
        "text" => NumFormat::Text(v["v"].as_str().expect("text").to_owned()),
        "index" => NumFormat::Index {
            key: key(),
            index: v["v"].as_i64().expect("index").to_string(),
        },
        "invalid" => NumFormat::Invalid {
            key: key(),
            error: error(
                v["kind"].as_str().expect("kind"),
                v["msg"].as_str().expect("msg"),
            ),
        },
        other => panic!("unknown number format tag {other}"),
    }
}

pub fn build(input: &J) -> Result<Workbook, Error> {
    let series = input["series"].as_array().expect("series");
    match input["layout"].as_str().expect("layout") {
        "category" => {
            let cats = &input["categories"];
            let levels = cats["levels"]
                .as_array()
                .expect("levels")
                .iter()
                .map(|level| {
                    level
                        .as_array()
                        .expect("level")
                        .iter()
                        .map(|pair| (pair[0].as_u64().expect("offset") as usize, value(&pair[1])))
                        .collect()
                })
                .collect();
            category_workbook(CategoryChartInput {
                categories: CategoriesInput {
                    depth: input["depth"].as_u64().expect("depth") as usize,
                    number_format: num_format(&cats["number_format"]),
                    levels,
                },
                series: series
                    .iter()
                    .map(|s| CategorySeriesInput {
                        name: value(&s["name"]),
                        number_format: num_format(&s["number_format"]),
                        values: values(&s["values"]),
                    })
                    .collect(),
            })
        }
        layout @ ("xy" | "bubble") => {
            let input = XyChartInput {
                number_format: num_format(&input["number_format"]),
                series: series
                    .iter()
                    .map(|s| XySeriesInput {
                        name: value(&s["name"]),
                        number_format: num_format(&s["number_format"]),
                        x_values: values(&s["x_values"]),
                        y_values: values(&s["y_values"]),
                        bubble_sizes: if layout == "bubble" {
                            values(&s["bubble_sizes"])
                        } else {
                            Vec::new()
                        },
                    })
                    .collect(),
            };
            if layout == "bubble" {
                bubble_workbook(input)
            } else {
                xy_workbook(input)
            }
        }
        other => panic!("unknown layout {other}"),
    }
}

pub fn blob(input: &J) -> Result<Vec<u8>, Error> {
    build(input)?.into_xlsx()
}

pub fn layout(input: &J) -> Layout {
    match input["layout"].as_str().expect("layout") {
        "category" => Layout::Category {
            depth: input["depth"].as_u64().expect("depth") as usize,
            leaf_count: input["leaf_count"].as_u64().expect("leaf_count") as usize,
        },
        "xy" => Layout::Xy,
        _ => Layout::Bubble,
    }
}

pub fn series_pos(r: &J) -> SeriesPos {
    SeriesPos {
        index: r["index"].as_u64().expect("index") as usize,
        len: r["len"].as_u64().expect("len") as usize,
        data_point_offset: r["data_point_offset"].as_u64().unwrap_or(0) as usize,
    }
}

fn u16_at(b: &[u8], at: usize) -> usize {
    u16::from_le_bytes([b[at], b[at + 1]]) as usize
}

fn u32_at(b: &[u8], at: usize) -> usize {
    u32::from_le_bytes(b[at..at + 4].try_into().expect("4 bytes")) as usize
}

/// Member names in central-directory order with their inflated bytes.
pub fn members(zip: &[u8]) -> Vec<(String, Vec<u8>)> {
    let eocd = zip.len() - 22;
    assert_eq!(u32_at(zip, eocd), 0x0605_4b50, "no comment-free end record");
    let count = u16_at(zip, eocd + 10);
    let mut at = u32_at(zip, eocd + 16);
    let mut out = Vec::with_capacity(count);
    for _ in 0..count {
        assert_eq!(u32_at(zip, at), 0x0201_4b50);
        let method = u16_at(zip, at + 10);
        let csize = u32_at(zip, at + 20);
        let usize_ = u32_at(zip, at + 24);
        let name_len = u16_at(zip, at + 28);
        let extra_len = u16_at(zip, at + 30);
        let comment_len = u16_at(zip, at + 32);
        let local = u32_at(zip, at + 42);
        let name = String::from_utf8(zip[at + 46..at + 46 + name_len].to_vec()).expect("name");
        let data_at = local + 30 + u16_at(zip, local + 26) + u16_at(zip, local + 28);
        let raw = &zip[data_at..data_at + csize];
        let data = match method {
            0 => raw.to_vec(),
            8 => {
                let mut d = Decompress::new(false);
                let mut buf = Vec::with_capacity(usize_);
                d.decompress_vec(raw, &mut buf, FlushDecompress::Finish)
                    .expect("inflate");
                buf
            }
            m => panic!("compression method {m}"),
        };
        assert_eq!(data.len(), usize_, "{name} size");
        out.push((name, data));
        at += 46 + name_len + extra_len + comment_len;
    }
    out
}

/// `docProps/core.xml` with both W3CDTF timestamps blanked.
pub fn mask_core(xml: &[u8]) -> Vec<u8> {
    let s = String::from_utf8(xml.to_vec()).expect("core.xml utf-8");
    let mut out = String::with_capacity(s.len());
    let mut rest = s.as_str();
    while let Some(at) = rest.find("dcterms:W3CDTF\">") {
        let start = at + "dcterms:W3CDTF\">".len();
        out.push_str(&rest[..start]);
        let end = rest[start..].find('<').expect("closing tag") + start;
        rest = &rest[end..];
    }
    out.push_str(rest);
    out.into_bytes()
}

pub fn member_map(zip: &[u8]) -> BTreeMap<String, Vec<u8>> {
    members(zip).into_iter().collect()
}
