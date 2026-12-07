//! Span storage and the fast-path parser, which must build exactly the tree T09's parser builds.

use super::*;

const SLIDE: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:sp><p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:spPr/><p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="en-US" dirty="0"/><a:t>Fish &amp; chips &#x20AC;5</a:t></a:r><a:r><a:t> </a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>
"#;

fn kid(d: &Document, p: NodeId, i: isize) -> NodeId {
    d.child_at(p, i).unwrap().unwrap()
}

#[test]
fn node_storage_is_compact() {
    assert!(
        std::mem::size_of::<Slot>() <= 64,
        "{}",
        std::mem::size_of::<Slot>()
    );
    assert!(
        std::mem::size_of::<Attr>() <= 48,
        "{}",
        std::mem::size_of::<Attr>()
    );
}

#[test]
fn attr_clone_outlives_its_document() {
    let d = Document::parse(br#"<r a="value one" b="x&amp;y"/>"#).unwrap();
    let copies: Vec<Attr> = d.attrs(d.root()).unwrap().to_vec();
    drop(d);
    let vals: Vec<&str> = copies.iter().map(|a| &*a.value).collect();
    assert_eq!(vals, ["value one", "x&y"]);
}

#[test]
fn adopted_strings_outlive_the_source_document() {
    let mut dst = Document::parse(b"<r/>").unwrap();
    let mut src = Document::parse(br#"<s><c k="kept value">text<d/>tail</c></s>"#).unwrap();
    let c = kid(&src, src.root(), 0);
    let root = dst.root();
    adopt_into(&mut dst, Place::Append(root), &mut src, c, &mut |_, _| {}).unwrap();
    drop(src);
    let moved = kid(&dst, dst.root(), 0);
    assert_eq!(
        dst.attr(moved, &QName::from_parts(None, "k")).unwrap(),
        Some("kept value")
    );
    assert_eq!(dst.text(moved).unwrap(), Some("text"));
    let out = String::from_utf8(dst.to_bytes()).unwrap();
    assert!(
        out.ends_with(r#"<r><c k="kept value">text<d/>tail</c></r>"#),
        "{out}"
    );
}

#[test]
fn editing_one_string_leaves_the_others() {
    let mut d = Document::parse(SLIDE.as_bytes()).unwrap();
    let r = d.root();
    let csld = kid(&d, r, 0);
    let tree = kid(&d, csld, 0);
    let sp = kid(&d, tree, 1);
    let body = kid(&d, sp, 2);
    let p = kid(&d, body, 2);
    let run = kid(&d, p, 0);
    let t = kid(&d, run, 1);
    assert_eq!(d.text(t).unwrap(), Some("Fish & chips €5"));
    d.set_text(t, Some("Fresh")).unwrap();
    let cnv = kid(&d, kid(&d, sp, 0), 0);
    d.set_attr(cnv, QName::from_parts(None, "name"), "Renamed")
        .unwrap();
    let t2 = kid(&d, kid(&d, p, 1), 0);
    assert_eq!(d.text(t2).unwrap(), Some(" "));
    let out = String::from_utf8(d.to_bytes()).unwrap();
    assert!(out.contains(r#"<a:t>Fresh</a:t>"#), "{out}");
    assert!(out.contains(r#"<p:cNvPr id="2" name="Renamed"/>"#), "{out}");
    assert!(out.contains(r#"<p:cNvPr id="1" name=""/>"#), "{out}");
}

#[test]
fn many_attribute_edits_keep_storage_bounded() {
    let mut d = Document::parse(br#"<r><a x="1"/><b y="2"/></r>"#).unwrap();
    let a = kid(&d, d.root(), 0);
    let b = kid(&d, d.root(), 1);
    for i in 0..20_000 {
        let q = QName::from_parts(None, "z");
        d.set_attr(a, q.clone(), &i.to_string()).unwrap();
        d.set_attr(b, q.clone(), &i.to_string()).unwrap();
        d.remove_attr(a, &q).unwrap();
        d.reclaim();
    }
    assert!(d.attr_pool_len() < 8192, "{}", d.attr_pool_len());
    let out = String::from_utf8(d.to_bytes()).unwrap();
    assert!(
        out.ends_with(r#"<r><a x="1"/><b y="2" z="19999"/></r>"#),
        "{out}"
    );
}

fn check(xml: &[u8]) -> FastCheck {
    fast_vs_exact(xml)
}

fn accepted(xml: &str) {
    assert!(
        fast::parse(xml.as_bytes()).is_some(),
        "fast path bailed on {xml:?}"
    );
    assert_eq!(check(xml.as_bytes()), FastCheck::Equal, "{xml:?}");
}

const RELS: &str = r#"<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>"#;

#[test]
fn fast_path_takes_common_ooxml() {
    accepted(SLIDE);
    accepted(RELS);
    let d = fast::parse(SLIDE.as_bytes()).unwrap();
    assert!(d.pool_len() > 0);
}

#[test]
fn fast_path_equals_exact_on_edge_cases() {
    let cases = [
        "<a/>",
        "\n <a/>\n ",
        "<a> </a>",
        "<a>\t</a>",
        "<a>\n  <b/>\n</a>",
        "<a>x<b/> <c/>\n</a>",
        "<a><b/> x </a>",
        "<a><b/> <!--c--> <c/></a>",
        "<a> <?pi d?> </a>",
        "<a>&#32;<b/> </a>",
        "<a> &amp; </a>",
        "<a>&lt;&gt;&amp;&quot;&apos;&#65;&#x42;&#x1F600;</a>",
        "<a xml:space=\"preserve\"> <b/> <c> </c></a>",
        "<a xml:space=\"preserve\"><b xml:space=\"default\"> <c/> </b></a>",
        "<a><b xml:space='default'> <c/> </b> <d/></a>",
        "<a>t<b/>  </a>",
        "<a><b>t</b>  <c/></a>",
        "<r xmlns='u:a' xmlns:p='u:b'><p:x p:k='1' k='2'/><y xmlns=''/></r>",
        "<r xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main'><a:t xml:lang='pl'>żółw</a:t></r>",
        "<a b=\"x\ty\nz\r\nw\rv\"/>",
        "<a b='&quot;&amp;&lt;&#9;&#10;'/>",
        "<a>]</a>",
        "<a>]]</a>",
        "<a>x]y</a>",
        "\u{feff}<?xml version='1.0' encoding='utf-8'?><a/>",
        "<?xml version=\"1.0\"?><a/>",
        "<?xml version='1.0' standalone='no' ?>\n<a/>",
        "<?xml  version = '1.0'  encoding = 'UTF-8'  standalone = 'yes' ?><a/>",
        "<!--pro--><?p x?>\n<a/><!--epi-->\n<?q?>",
        "<a><!----></a>",
        "<a><?t?><?u   spaced data ?></a>",
        "<a  b = '1'\n c='2' />",
        "<a></a >",
        "<p:a xmlns:p='u:p'></p:a  >",
        "<a>é<b/>ü</a>",
        "<a>  é</a>",
        "<a>\u{ff01}\u{ef80}</a>",
        "<a><b/>tail&amp;more<c/></a>",
        "<a><b/><c/>  </a>",
        "<x:a xmlns:x='http://www.w3.org/1999/xhtml'><x:b/></x:a>",
        "<a xmlns:xsi='http://www.w3.org/2001/XMLSchema-instance' xsi:type='t'/>",
        "<a>x\ry</a>",
        "<a>\r\n  <b/>\r\n</a>",
        "<a:t xmlns:a='u:a'>  \r\n  </a:t>",
        "<a>  \r  <b/></a>",
        "<a>\r\n\r\n<b/>t\r\n</a>",
        "<a>\r\né</a>",
        "<a><b/>\r\n<!--c\r\nd--><?p e\rf?></a>",
        "<a><unknownElement-x.y unknownAttr_1='v'/></a>",
    ];
    for c in cases {
        accepted(c);
    }
    let long = [
        format!("<a>{}\r\nx</a>", " ".repeat(350)),
        format!("<a>{}<b/></a>", "\r\n ".repeat(400)),
        format!("<a><b/>{}\ré{}</a>", " ".repeat(299), "\n".repeat(301)),
        format!("<a:t xmlns:a='u'>{}\r</a:t>", " ".repeat(700)),
    ];
    for c in &long {
        accepted(c);
    }
}

#[test]
fn fast_path_bails_to_exact() {
    let cases: &[&[u8]] = &[
        b"",
        b"   ",
        b"<!DOCTYPE a><a/>",
        b"<a>&nbsp;</a>",
        b"<?xml version='1.0' encoding='ISO-8859-1'?><a/>",
        b"<?xml version='1.1'?><a/>",
        b"\xff\xfe<\x00a\x00/\x00>\x00",
        "<ą/>".as_bytes(),
        "<a b\u{0105}='1'/>".as_bytes(),
        b"<a><![CDATA[x]]></a>",
        b"<a xml:id='x'/>",
        b"<a>]]></a>",
        b"<p:a/>",
        b"<a xmlns:p=''/>",
        b"<a b='1' b='2'/>",
        b"<a xmlns:p='u' xmlns:q='u' p:b='1' q:b='2'/>",
        b"<a xml:space='bogus'/>",
        b"<?xml-stylesheet href='x'?><a/>",
        b" <?xml version='1.0'?><a/>",
        b"<a>&#X41;</a>",
        b"<a>&#0;</a>",
        b"<a/>x",
        b"<a>",
        b"<a></b>",
        b"<a b=c/>",
        b"<a b='1'c='2'/>",
        b"<a xmlns='rel ative'/>",
        b"<a>\x01</a>",
        "<a>\u{fffe}</a>".as_bytes(),
        b"<a><!-- x -- y --></a>",
        b"<a:b:c xmlns:a='u'/>",
        b"<a b='<'/>",
        b"<a xmlns:xml='http://www.w3.org/XML/1998/namespace'/>",
        b"<?pi:x?><a/>",
        b"<a/><b/>",
        b"x<a/>",
        b"<?xml version='1.0' encoding='UTF-8'?>\xef\xbb\xbf<a/>",
    ];
    for &c in cases {
        assert!(
            fast::parse(c).is_none(),
            "fast path took {:?}",
            String::from_utf8_lossy(c)
        );
        assert_eq!(check(c), FastCheck::Bailed);
    }
    let deep = format!("{}{}", "<a>".repeat(300), "</a>".repeat(300));
    assert!(fast::parse(deep.as_bytes()).is_none());
}

#[test]
fn rejections_are_exact_parser_errors() {
    let cases: &[&[u8]] = &[
        b"",
        b"   ",
        b"<a xml:id='x'><b xml:id='x'/></a>",
        b"<p:a/>",
        b"<a b='1' b='2'/>",
        b"<a></b>",
        b"<a>",
        b"<a/>x",
        b"<a>]]></a>",
        b"<a>&#0;</a>",
        b"<a>\x01</a>",
        b"<a xmlns:p=''/>",
    ];
    for &c in cases {
        let exact = parse::parse(c).map(|d| d.to_bytes());
        let got = Document::parse(c).map(|d| d.to_bytes());
        assert!(exact.is_err(), "{:?}", String::from_utf8_lossy(c));
        assert_eq!(
            format!("{got:?}"),
            format!("{exact:?}"),
            "{:?}",
            String::from_utf8_lossy(c)
        );
    }
}

#[test]
fn fast_trees_stay_editable() {
    let mut d = fast::parse(SLIDE.as_bytes()).unwrap();
    let mut other = fast::parse(RELS.as_bytes()).unwrap();
    let rel = kid(&other, other.root(), 0);
    let root = d.root();
    let k = d.deep_copy(rel).unwrap_err();
    assert!(matches!(k, crate::error::Error::Value(_)));
    adopt_into(&mut d, Place::Append(root), &mut other, rel, &mut |_, _| {}).unwrap();
    drop(other);
    let moved = d.child_at(root, -1).unwrap().unwrap();
    let copy = d.deep_copy(moved).unwrap();
    d.append(root, copy).unwrap();
    let out = String::from_utf8(d.to_bytes()).unwrap();
    assert_eq!(
        out.matches(r#"Target="../slideLayouts/slideLayout1.xml""#)
            .count(),
        2,
        "{out}"
    );
}

fn fuzz_cases() -> u32 {
    std::env::var("RUSTY_PPTX_FUZZ_CASES")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(3000)
}

/// Random documents over the constructs the fast path handles, then mutated byte-wise.
fn random_doc(seed: u64, muts: &[(u16, u8)]) -> Vec<u8> {
    let mut x = seed | 1;
    let mut next = move |n: u64| {
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        x % n
    };
    const NAMES: &[&str] = &["a", "p:sp", "a:t", "q:x", "r", "b", "xml:lang", "Unknown_1"];
    const TEXT: &[&str] = &[
        " ",
        "\n  ",
        "\t",
        "x",
        "&amp;",
        "&#32;",
        "&#x20AC;",
        "é",
        "]",
        "&lt;b&gt;",
        " y ",
        "\r\n",
        "  \r\n  ",
        "\r",
        "\r\r\n",
        "\r\né",
    ];
    const ODD_TEXT: &[&str] = &["]]>", "&q;", "\u{ffff}", "&#0;", "<![CDATA[c]]>"];
    const VALS: &[&str] = &[
        "1", "", " a\tb\n", "&quot;", "&#38;", "preserve", "default", "x\r\ny",
    ];
    const ODD_VALS: &[&str] = &["<", "&x;", "&amp"];
    fn decls(n: u64) -> &'static str {
        [
            "",
            " xmlns:p='u:p'",
            " xmlns='u:d'",
            " xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' xmlns:q='u:q'",
            " xmlns=''",
            " xml:space='preserve'",
            " xml:space='default'",
        ][n as usize]
    }
    let mut out = String::new();
    if next(3) == 0 {
        out.push_str("<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n");
    }
    if next(4) == 0 {
        out.push_str("<!--c-->");
    }
    let mut stack: Vec<&str> = Vec::new();
    out.push_str("<r xmlns:p='u:p' xmlns:q='u:q' xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main'");
    out.push_str(decls(next(7)));
    out.push('>');
    stack.push("r");
    for _ in 0..next(40) {
        match next(8) {
            0..=2 => {
                let n = NAMES[next(NAMES.len() as u64 - 1) as usize];
                out.push('<');
                out.push_str(n);
                out.push_str(decls(next(7)));
                for i in 0..next(3) {
                    let an = ["k", "p:k", "q:k", "xml:space"][((i + next(4)) % 4) as usize];
                    let v = if next(10) == 0 {
                        ODD_VALS[next(ODD_VALS.len() as u64) as usize]
                    } else {
                        VALS[next(VALS.len() as u64) as usize]
                    };
                    out.push_str(&format!(" {an}{i}='{v}'"));
                }
                if next(3) == 0 {
                    out.push_str("/>");
                } else {
                    out.push('>');
                    stack.push(n);
                }
            }
            3..=5 if next(12) == 0 => out.push_str(ODD_TEXT[next(ODD_TEXT.len() as u64) as usize]),
            3..=5 => out.push_str(TEXT[next(TEXT.len() as u64) as usize]),
            6 => {
                if stack.len() > 1 {
                    out.push_str(&format!("</{}>", stack.pop().unwrap()));
                }
            }
            _ => out.push_str(["<!--x-->", "<?pi d?>", "<?t?>", " "][next(4) as usize]),
        }
    }
    while let Some(n) = stack.pop() {
        out.push_str(&format!("</{n}>"));
    }
    let mut b = out.into_bytes();
    for &(at, byte) in muts {
        if !b.is_empty() {
            let i = at as usize % b.len();
            match byte % 3 {
                0 => b[i] = byte,
                1 => b.insert(i, byte),
                _ => {
                    b.remove(i);
                }
            }
        }
    }
    b
}

proptest::proptest! {
    #![proptest_config(proptest::prelude::ProptestConfig::with_cases(fuzz_cases()))]

    #[test]
    fn fast_matches_exact_or_bails(seed in proptest::prelude::any::<u64>(),
                                   muts in proptest::collection::vec((0u16..4096, proptest::prelude::any::<u8>()), 0..3)) {
        let doc = random_doc(seed, &muts);
        let c = fast_vs_exact(&doc);
        proptest::prop_assert!(!matches!(c, FastCheck::Mismatch(_)), "{:?}: {:?}", String::from_utf8_lossy(&doc), c);
    }
}

#[test]
fn random_documents_mostly_take_the_fast_path() {
    let mut taken = 0;
    for seed in 0..2000u64 {
        if fast_vs_exact(&random_doc(seed * 7919 + 1, &[])) == FastCheck::Equal {
            taken += 1;
        }
    }
    assert!(
        taken > 400,
        "only {taken} of 2000 unmutated documents took the fast path"
    );
}

#[test]
fn taken_strings_no_longer_depend_on_the_pool() {
    let mut d = Document::parse(br#"<r a="value"><c k="v">text</c>tail</r>"#).unwrap();
    let c = kid(&d, d.root(), 0);
    let s = d.slot_of(c).unwrap();
    let texts = d.take_texts(s);
    let attrs = d.take_attrs(s);
    assert_eq!(texts.text.as_deref(), Some("text"));
    assert!(!texts.text.as_ref().unwrap().is_span());
    assert!(!texts.tail.as_ref().unwrap().is_span());
    assert_eq!(&*attrs[0].value, "v");
    assert!(!attrs[0].value.is_span());
}

#[test]
fn clone_owns_its_strings_and_drops_the_pool() {
    let d = Document::parse(SLIDE.as_bytes()).unwrap();
    assert!(d.pool_len() > 0);
    let c = d.clone();
    assert_eq!(c.pool_len(), 0);
    assert!(c.texts.iter().all(|p| {
        [&p.text, &p.tail]
            .into_iter()
            .flatten()
            .all(|v| !v.is_span())
    }));
    assert!(c.attrs.iter().all(|a| !a.value.is_span()));
    drop(d);
    assert_eq!(
        c.to_bytes(),
        Document::parse(SLIDE.as_bytes()).unwrap().to_bytes()
    );
}

#[test]
fn reclaiming_span_text_allocates_no_copy() {
    const LEN: usize = if cfg!(miri) { 4_000 } else { 4_000_000 };
    let source = format!("<r><c>{}</c></r>", "x".repeat(LEN));
    let mut allocated = [0usize; 2];
    for (i, parse) in [Document::parse_fast as fn(&[u8]) -> _, |b| {
        Document::parse_exact(b).ok()
    }]
    .into_iter()
    .enumerate()
    {
        let mut d = parse(source.as_bytes()).unwrap();
        let c = kid(&d, d.root(), 0);
        let before = super::counting::total();
        d.remove(c).unwrap();
        d.reclaim();
        allocated[i] = super::counting::total() - before;
        assert!(d.to_bytes().ends_with(b"<r/>"));
    }
    assert!(
        allocated[0] <= allocated[1] + 4096,
        "fast {} B, exact {} B",
        allocated[0],
        allocated[1]
    );
}
