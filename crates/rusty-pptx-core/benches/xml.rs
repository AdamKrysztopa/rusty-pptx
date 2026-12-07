use std::fmt::Write as _;
use std::hint::black_box;

use criterion::{Criterion, Throughput, criterion_group, criterion_main};
use rusty_pptx_core::xml::{Document, parse_many_with};

#[path = "support/deck.rs"]
mod deck;

/// A slide shaped like python-pptx output: 40 text shapes, 2 paragraphs x 3 runs each.
fn slide_xml(words: &str) -> String {
    let mut s = String::from(concat!(
        r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>"#,
        "\n",
        r#"<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" "#,
        r#"xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" "#,
        r#"xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">"#,
        r#"<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/>"#,
        r#"</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>"#,
        r#"<a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>"#,
    ));
    for i in 0..40 {
        let _ = write!(
            s,
            r#"<p:sp><p:nvSpPr><p:cNvPr id="{id}" name="TextBox {i}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="2743200" cy="914400"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/></p:spPr><p:txBody><a:bodyPr wrap="none"><a:spAutoFit/></a:bodyPr><a:lstStyle/>"#,
            id = i + 2,
            x = 457200 * (i % 8),
            y = 685800 * (i / 8),
        );
        for p in 0..2 {
            s.push_str("<a:p>");
            for r in 0..3 {
                let _ = write!(
                    s,
                    r#"<a:r><a:rPr lang="en-US" sz="1800" b="{b}" dirty="0"/><a:t>{words} {i} {p} {r} &amp; {words}</a:t></a:r>"#,
                    b = r % 2,
                );
            }
            s.push_str("</a:p>");
        }
        s.push_str("</p:txBody></p:sp>");
    }
    s.push_str(r#"</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"#);
    s
}

fn benches(c: &mut Criterion) {
    let slides = [
        ("slide", slide_xml("Shape paragraph run text")),
        ("slide_pl", slide_xml("Zażółć gęślą jaźń, źdźbło")),
        ("slide_cjk", slide_xml("日本語のテキスト 中文文本 한국어")),
    ];
    if let Ok(path) = std::env::var("RUSTY_PPTX_BENCH_DUMP") {
        for (name, xml) in &slides {
            std::fs::write(format!("{path}.{name}.xml"), xml).expect("dump slide");
        }
    }
    let mut g = c.benchmark_group("xml");
    for (name, xml) in &slides {
        let doc = Document::parse(xml.as_bytes()).expect("slide parses");
        g.throughput(Throughput::Bytes(xml.len() as u64));
        g.bench_function(format!("parse_{name}"), |b| {
            b.iter(|| Document::parse(black_box(xml.as_bytes())).expect("parse"))
        });
        g.bench_function(format!("parse_exact_{name}"), |b| {
            b.iter(|| Document::parse_exact(black_box(xml.as_bytes())).expect("parse"))
        });
        g.bench_function(format!("serialize_{name}"), |b| {
            let mut out = Vec::with_capacity(xml.len() + 64);
            b.iter(|| {
                out.clear();
                black_box(&doc).serialize(&mut out);
                black_box(out.len())
            })
        });
    }
    g.finish();
}

/// deck300's 683 registered parts with every tree kept until the batch is done.
fn deck300(c: &mut Criterion) {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../../bench/fixtures/deck300.pptx"
    );
    let zip = std::fs::read(path).expect("bench/fixtures/deck300.pptx");
    let owned = deck::registered_parts(&zip);
    assert_eq!(owned.len(), 683);
    let parts: Vec<&[u8]> = owned.iter().map(|(_, d)| d.as_slice()).collect();
    let bytes: usize = parts.iter().map(|p| p.len()).sum();
    let mut g = c.benchmark_group("deck300");
    g.throughput(Throughput::Bytes(bytes as u64));
    g.sample_size(30);
    for (label, f) in [
        ("fast", Document::parse as fn(&[u8]) -> _),
        ("exact", Document::parse_exact as fn(&[u8]) -> _),
    ] {
        for w in [1, 4] {
            g.bench_function(format!("{label}_{w}w"), |b| {
                b.iter_with_large_drop(|| parse_many_with(black_box(&parts), w, f))
            });
        }
    }
    g.finish();
}

/// 64 parts of 4,000 elements named from 2,000 names outside the OOXML vocabulary: the
/// names are interned once, then every parse of every part meets them again.
fn unknown_names(c: &mut Criterion) {
    let mut g = c.benchmark_group("unknown_names");
    g.sample_size(30);
    for (label, prefix) in [("short", "u"), ("long", "an-unknown-long-name-")] {
        let owned: Vec<Vec<u8>> = (0..64)
            .map(|p| {
                let mut s = String::from("<root>");
                for i in 0..4000 {
                    let _ = write!(s, "<{prefix}{}/>", (i * 7 + p) % 2000);
                }
                s.push_str("</root>");
                s.into_bytes()
            })
            .collect();
        let parts: Vec<&[u8]> = owned.iter().map(Vec::as_slice).collect();
        for w in [1, 4] {
            g.bench_function(format!("{label}_{w}w"), |b| {
                b.iter_with_large_drop(|| parse_many_with(black_box(&parts), w, Document::parse))
            });
        }
    }
    g.finish();
}

criterion_group!(xml, benches, deck300, unknown_names);
criterion_main!(xml);
