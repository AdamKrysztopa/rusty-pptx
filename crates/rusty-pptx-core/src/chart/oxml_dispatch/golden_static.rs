//! The class-level factories of the goldens (`new_title`, `new_chart`, ...): typed calls, each
//! answering the encoding of what upstream returned.

use serde_json::Value;

use crate::chart::{oxml_chart, oxml_datalabel as datalabel, oxml_series as series, oxml_title};
use crate::oxml::pyval::PyVal;
use crate::xml::Document;

fn detached_json(doc: &Document, n: crate::xml::NodeId) -> Value {
    serde_json::json!({ "detached": super::golden::tostring(doc, n) })
}

pub(crate) fn run(class: &str, member: &str, arg: &Option<PyVal>) -> Option<Value> {
    let mut doc = Document::parse(b"<x/>").unwrap();
    match (class, member) {
        ("CT_Title", "new_title") => {
            let n = oxml_title::new_title(&mut doc).unwrap();
            Some(detached_json(&doc, n))
        }
        ("CT_Chart", "new_chart") => {
            let text = arg
                .as_ref()
                .map_or_else(String::new, |v| v.str().expect("a str"));
            let xml = oxml_chart::new_chart_xml(&text);
            Some(match Document::parse(xml.as_bytes()) {
                Ok(parsed) => detached_json(&parsed, parsed.root()),
                Err(e) => {
                    serde_json::json!({ "error": ["lxml.etree.XMLSyntaxError", e.to_string()] })
                }
            })
        }
        ("CT_DPt", "new_dPt") => {
            let n = series::new_d_pt(&mut doc).unwrap();
            Some(detached_json(&doc, n))
        }
        ("CT_DLbl", "new_dLbl") => {
            let n = datalabel::new_d_lbl(&mut doc).unwrap();
            Some(detached_json(&doc, n))
        }
        ("CT_DLbls", "new_dLbls") => {
            let n = datalabel::new_d_lbls(&mut doc).unwrap();
            Some(detached_json(&doc, n))
        }
        _ => None,
    }
}
