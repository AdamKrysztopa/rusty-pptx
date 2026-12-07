//! The XML parts python-pptx parses when it opens a deck: `[Content_Types].xml`, every
//! `.rels` member and the parts whose content type `pptx/__init__.py` maps to an XmlPart.

use rusty_pptx_core::xml::{Document, QName};

const XML_PART_TYPES: &[&str] = &[
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
    "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.template.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideshow.main+xml",
    "application/vnd.openxmlformats-package.core-properties+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesMaster+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml",
    "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
];

fn u16_at(b: &[u8], i: usize) -> usize {
    u16::from_le_bytes([b[i], b[i + 1]]) as usize
}

fn u32_at(b: &[u8], i: usize) -> usize {
    u32::from_le_bytes([b[i], b[i + 1], b[i + 2], b[i + 3]]) as usize
}

struct Entry {
    name: String,
    method: usize,
    data_at: usize,
    csize: usize,
    usize_: usize,
}

fn entries(zip: &[u8]) -> Vec<Entry> {
    let eocd = (0..zip.len().saturating_sub(21))
        .rev()
        .find(|&i| zip[i..].starts_with(&[0x50, 0x4b, 0x05, 0x06]))
        .expect("end of central directory");
    let (count, mut p) = (u16_at(zip, eocd + 10), u32_at(zip, eocd + 16));
    let mut out = Vec::with_capacity(count);
    for _ in 0..count {
        assert!(
            zip[p..].starts_with(&[0x50, 0x4b, 0x01, 0x02]),
            "central directory entry"
        );
        let (n, e, c) = (
            u16_at(zip, p + 28),
            u16_at(zip, p + 30),
            u16_at(zip, p + 32),
        );
        let local = u32_at(zip, p + 42);
        out.push(Entry {
            name: String::from_utf8_lossy(&zip[p + 46..p + 46 + n]).into_owned(),
            method: u16_at(zip, p + 10),
            data_at: local + 30 + u16_at(zip, local + 26) + u16_at(zip, local + 28),
            csize: u32_at(zip, p + 20),
            usize_: u32_at(zip, p + 24),
        });
        p += 46 + n + e + c;
    }
    out
}

fn inflate(zip: &[u8], e: &Entry) -> Vec<u8> {
    use std::io::Read;
    let raw = &zip[e.data_at..e.data_at + e.csize];
    match e.method {
        0 => raw.to_vec(),
        8 => {
            let mut out = Vec::with_capacity(e.usize_);
            flate2::read::DeflateDecoder::new(raw)
                .read_to_end(&mut out)
                .expect("inflate");
            out
        }
        m => panic!("{}: compression method {m}", e.name),
    }
}

pub fn registered_parts(zip: &[u8]) -> Vec<(String, Vec<u8>)> {
    let all = entries(zip);
    let ct = all
        .iter()
        .find(|e| e.name == "[Content_Types].xml")
        .expect("content types");
    let doc = Document::parse(&inflate(zip, ct)).expect("content types parse");
    let attr = |n, k: &str| {
        doc.attr(n, &QName::from_parts(None, k))
            .unwrap()
            .unwrap_or("")
            .to_owned()
    };
    let mut defaults = Vec::new();
    let mut overrides = Vec::new();
    for c in doc.children(doc.root()).unwrap() {
        match doc.name(c).unwrap().local().as_str() {
            "Default" => defaults.push((
                attr(c, "Extension").to_ascii_lowercase(),
                attr(c, "ContentType"),
            )),
            "Override" => overrides.push((attr(c, "PartName"), attr(c, "ContentType"))),
            _ => {}
        }
    }
    all.iter()
        .filter(|e| {
            let n = &e.name;
            if n == "[Content_Types].xml" || n.ends_with(".rels") {
                return true;
            }
            let partname = format!("/{n}");
            let ext = n.rsplit('.').next().unwrap_or("").to_ascii_lowercase();
            let ctype = overrides
                .iter()
                .find(|(p, _)| p.eq_ignore_ascii_case(&partname))
                .or_else(|| defaults.iter().find(|(e, _)| *e == ext))
                .map(|(_, c)| c.as_str());
            ctype.is_some_and(|c| XML_PART_TYPES.contains(&c))
        })
        .map(|e| (e.name.clone(), inflate(zip, e)))
        .collect()
}
