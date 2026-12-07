//! Expected values come from lxml 6.1.3 / libxml2 2.14.6 with python-pptx's parser settings.

use super::*;
use crate::error::Error;

const DECL: &str = "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n";

fn rt(xml: &[u8]) -> String {
    let doc =
        Document::parse(xml).unwrap_or_else(|e| panic!("{:?}: {e}", String::from_utf8_lossy(xml)));
    let out = String::from_utf8(doc.to_bytes()).unwrap();
    out.strip_prefix(DECL)
        .unwrap_or_else(|| panic!("no declaration: {out:?}"))
        .to_owned()
}

fn err(xml: &[u8]) -> (String, u64, u64) {
    match Document::parse(xml) {
        Err(Error::XmlSyntax { msg, line, col, .. }) => (msg, line, col),
        Err(e) => panic!("unexpected error {e:?}"),
        Ok(d) => panic!(
            "accepted {:?}: {:?}",
            String::from_utf8_lossy(xml),
            d.to_bytes()
        ),
    }
}

fn assert_err(xml: &[u8], msg: &str, line: u64, col: u64) {
    assert_eq!(
        err(xml),
        (msg.to_owned(), line, col),
        "{:?}",
        String::from_utf8_lossy(xml)
    );
}

#[test]
fn utf8_utf16_inputs() {
    let expected = "<a>żółw</a>";
    assert_eq!(rt("<a>żółw</a>".as_bytes()), expected);
    assert_eq!(rt("\u{FEFF}<a>żółw</a>".as_bytes()), expected);
    let mut le = vec![0xFF, 0xFE];
    le.extend("<a>żółw</a>".encode_utf16().flat_map(u16::to_le_bytes));
    assert_eq!(rt(&le), expected);
    let mut be = vec![0xFE, 0xFF];
    be.extend("<a>żółw</a>".encode_utf16().flat_map(u16::to_be_bytes));
    assert_eq!(rt(&be), expected);
    let nobom: Vec<u8> = "<?xml version='1.0' encoding='UTF-16'?><a>żółw</a>"
        .encode_utf16()
        .flat_map(u16::to_le_bytes)
        .collect();
    assert_eq!(rt(&nobom), expected);
    assert_eq!(
        rt(b"<?xml version='1.0' encoding='ISO-8859-1'?><a>\xe9</a>"),
        "<a>é</a>"
    );
    assert_eq!(
        rt(b"<?xml version='1.0' encoding='windows-1252'?><a>\x80</a>"),
        "<a>€</a>"
    );
    assert_eq!(
        rt(b"\xef\xbb\xbf<?xml version='1.0' encoding='ISO-8859-1'?><a>\xc3\xa9</a>"),
        "<a>é</a>"
    );
    assert_err(b"<a>\xe9</a>", "Invalid bytes in character encoding", 1, 4);
    assert_err(
        b"<?xml version='1.0' encoding='bogus'?><a/>",
        "Unsupported encoding: bogus",
        1,
        37,
    );
    assert_err(
        b"<?xml version='1.0' encoding='US-ASCII'?><a>\xe9</a>",
        "Invalid bytes in character encoding",
        1,
        40,
    );
    assert_err(
        b"<?xml version='1.0' encoding='UTF-16'?><a/>",
        "Blank needed here",
        1,
        38,
    );
}

#[test]
fn xml_space_preserve() {
    assert_eq!(
        rt(b"<a xml:space='preserve'> <b/> </a>"),
        r#"<a xml:space="preserve"> <b/> </a>"#
    );
    assert_eq!(
        rt(b"<a xml:space='preserve'><c> <b/> </c></a>"),
        r#"<a xml:space="preserve"><c> <b/> </c></a>"#
    );
    assert_eq!(
        rt(b"<a xml:space='preserve'><c xml:space='default'> <b/> </c></a>"),
        r#"<a xml:space="preserve"><c xml:space="default"><b/></c></a>"#
    );
    assert_eq!(
        rt(b"<a xml:space='bogus'> <b/> </a>"),
        r#"<a xml:space="bogus"><b/></a>"#
    );
    let doc = Document::parse(b"<a xml:space='preserve'> <b/> </a>").unwrap();
    let space = QName::from_parts(Some(ns::XML_NS), "space");
    assert_eq!(doc.attr(doc.root(), &space).unwrap(), Some("preserve"));
    assert_eq!(
        doc.attrs(doc.root()).unwrap()[0]
            .prefix
            .as_ref()
            .map(|p| p.as_str()),
        Some("xml")
    );
}

#[test]
fn char_refs() {
    assert_eq!(
        rt(b"<a>&#32;&#x20AC;&#13;&#9;&#10;</a>"),
        "<a> €&#13;\t\n</a>"
    );
    assert_eq!(
        rt(b"<a b='&#x20;&#9;&#13;&#10;'/>"),
        r#"<a b=" &#9;&#13;&#10;"/>"#
    );
    assert_eq!(
        rt(b"<a b='&#60;&#38;&#62;&#34;'>&#60;&#38;&#62;&#34;</a>"),
        r#"<a b="&lt;&amp;&gt;&quot;">&lt;&amp;&gt;"</a>"#
    );
    assert_err(
        b"<a>&#0;</a>",
        "xmlParseCharRef: invalid xmlChar value 0",
        1,
        8,
    );
    assert_err(
        b"<a>&#xD800;</a>",
        "xmlParseCharRef: invalid xmlChar value 55296",
        1,
        12,
    );
    assert_err(
        b"<a>&#x110000;</a>",
        "xmlParseCharRef: character reference out of bounds",
        1,
        14,
    );
    assert_err(b"<a>&#xZ;</a>", "CharRef: invalid hexadecimal value", 1, 7);
    assert_err(b"<a>&#12a;</a>", "CharRef: invalid decimal value", 1, 8);
    assert_err(
        b"<a>&#;</a>",
        "xmlParseCharRef: invalid xmlChar value 0",
        1,
        7,
    );
}

#[test]
fn duplicate_attr_rejected() {
    assert_err(b"<a x='1' x='2'/>", "Attribute x redefined", 1, 15);
    assert_err(
        b"<a>\n  <b>\n    <c x='1' x='2'/>\n  </b>\n</a>",
        "Attribute x redefined",
        3,
        19,
    );
    assert_err(
        b"<a\n  x='1'\n  y='2'\n  x='3'/>",
        "Attribute x redefined",
        4,
        8,
    );
    assert_err(
        b"<a xmlns:p='u' xmlns:q='u' p:x='1' q:x='2'/>",
        "Namespaced Attribute x in 'u' redefined",
        1,
        43,
    );
}

#[test]
fn undeclared_prefix_rejected() {
    assert_err(b"<p:a/>", "Namespace prefix p on a is not defined", 1, 5);
    assert_err(
        b"<a p:x='1'/>",
        "Namespace prefix p for x on a is not defined",
        1,
        11,
    );
    assert_err(
        b"<r>\n\n  <p:x/>\n</r>",
        "Namespace prefix p on x is not defined",
        3,
        7,
    );
    assert_err(
        b"<a xmlns:p=''/>",
        "xmlns:p: Empty XML namespace is not allowed",
        1,
        14,
    );
    assert_err(
        b"<xmlns:a/>",
        "Namespace prefix xmlns on a is not defined",
        1,
        9,
    );
    // the last diagnostic is a warning, so lxml accepts the document
    assert_eq!(
        rt(b"<a><p:b/><c xml:space='bogus'/></a>"),
        r#"<a><p:b/><c xml:space="bogus"/></a>"#
    );
}

#[test]
fn second_root_rejected() {
    assert_err(
        b"<a/><b/>",
        "Extra content at the end of the document",
        1,
        5,
    );
    assert_err(
        b"<a>\n</a>\n<b/>",
        "Extra content at the end of the document",
        3,
        1,
    );
    assert_err(b"<a/>  x", "Extra content at the end of the document", 1, 7);
    assert_err(
        b"<a/>&amp;",
        "Extra content at the end of the document",
        1,
        5,
    );
    assert_err(b"x<a/>", "Start tag expected, '<' not found", 1, 1);
    assert_err(b"", "Document is empty", 1, 1);
    assert_eq!(rt(b"<a></a><!--x-->  <?p?>  "), "<a/>");
}

#[test]
fn depth_limit_256_like_libxml2() {
    let nest = |d: usize| format!("{}{}", "<a>".repeat(d), "</a>".repeat(d));
    assert!(Document::parse(nest(256).as_bytes()).is_ok());
    let leaf = format!("{}<b/>{}", "<a>".repeat(255), "</a>".repeat(255));
    assert!(Document::parse(leaf.as_bytes()).is_ok());
    assert_err(
        nest(257).as_bytes(),
        "Excessive depth in document: 256, use XML_PARSE_HUGE option",
        1,
        771,
    );
}

#[test]
fn error_line_col() {
    assert_err(
        b"<a>\n<b></c>\n</a>",
        "Opening and ending tag mismatch: b line 2 and c",
        2,
        8,
    );
    assert_err(
        "<a>\n  żółw &u;</a>".as_bytes(),
        "Entity 'u' not defined",
        2,
        11,
    );
    assert_err(
        b"<a>\r\n<b>\r\n<!-- -- -->\r\n</b></a>",
        "Double hyphen within comment: <!-- ",
        3,
        6,
    );
    assert_err(b"<a><b>", "Premature end of data in tag b line 1", 1, 7);
    assert_err(b"<a>\x01</a>", "PCDATA invalid Char value 1", 1, 4);
    assert_err(b"<a>]]></a>", "Sequence ']]>' not allowed in content", 1, 4);
    assert_err(
        b"<a b='<'/>",
        "Unescaped '<' not allowed in attributes values",
        1,
        7,
    );
    assert_err(b"<a b='1'c='2'/>", "attributes construct error", 1, 9);
    assert_err(
        b" <?xml version='1.0'?><a/>",
        "XML declaration allowed only at the start of the document",
        1,
        7,
    );
    assert_err(
        b"<?xml version='2.0'?><a/>",
        "Unsupported version '2.0'",
        1,
        20,
    );
}

#[test]
fn test_whitespace_only_text_kept() {
    let a = "http://schemas.openxmlformats.org/drawingml/2006/main";
    let xml = format!("<a:p xmlns:a='{a}'><a:r><a:t> </a:t></a:r><a:r><a:t>\n\t</a:t></a:r></a:p>");
    let doc = Document::parse(xml.as_bytes()).unwrap();
    let texts: Vec<_> = descendants(&doc, doc.root())
        .into_iter()
        .filter(|&n| doc.name(n).unwrap() == crate::qn!("a:t"))
        .map(|n| doc.text(n).unwrap().map(str::to_owned))
        .collect();
    assert_eq!(texts, [Some(" ".to_owned()), Some("\n\t".to_owned())]);
    assert_eq!(
        rt(xml.as_bytes()),
        format!(r#"<a:p xmlns:a="{a}"><a:r><a:t> </a:t></a:r><a:r><a:t>"#)
            + "\n\t</a:t></a:r></a:p>"
    );
    assert_eq!(rt(b"<a> \r</a>"), "<a>\n</a>");
}

#[test]
fn blank_text_between_elements_dropped() {
    assert_eq!(rt(b"<a> <b/> </a>"), "<a><b/></a>");
    assert_eq!(rt(b"<a><b/>\n  <c/>\n</a>"), "<a><b/><c/></a>");
    assert_eq!(rt(b"<a>x <b/> </a>"), "<a>x <b/> </a>");
    assert_eq!(rt(b"<a> <b/>x</a>"), "<a><b/>x</a>");
    assert_eq!(rt(b"<a> <!--c--> </a>"), "<a><!--c--></a>");
    assert_eq!(rt(b"<a>&#32;<b/> </a>"), "<a> <b/> </a>");
    assert_eq!(rt(b"<a> &#32;<b/></a>"), "<a>  <b/></a>");
    assert_eq!(rt(b"<a> <![CDATA[ ]]> <b/></a>"), "<a>  <b/></a>");
    assert_eq!(rt(b"<a>\r\n<b/></a>"), "<a><b/></a>");
    let long = format!("<a><b/>{}<c/></a>", " ".repeat(400));
    assert_eq!(rt(long.as_bytes()), "<a><b/><c/></a>");
    let doc = Document::parse(b"<a>\n  <b/>\n  <c/>\n</a>").unwrap();
    let kids: Vec<_> = doc.children(doc.root()).unwrap().collect();
    assert_eq!(doc.text(doc.root()).unwrap(), None);
    assert!(kids.iter().all(|&k| doc.tail(k).unwrap().is_none()));
}

#[test]
fn test_prefix_in_attribute_value_kept() {
    let xml = concat!(
        r#"<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" "#,
        r#"xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" "#,
        r#"xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" "#,
        r#"xmlns:p14="http://schemas.microsoft.com/office/powerpoint/2010/main" "#,
        r#"mc:Ignorable="p14"><mc:AlternateContent><mc:Choice Requires="p14">"#,
        r#"<p14:x xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xsi:type="p14:T"/>"#,
        r#"</mc:Choice></mc:AlternateContent></p:sld>"#
    );
    assert_eq!(rt(xml.as_bytes()), xml);
    let doc = Document::parse(xml.as_bytes()).unwrap();
    let root = doc.root();
    assert_eq!(doc.ns_decls(root).unwrap().len(), 4);
    let nsmap = doc.nsmap_in_scope(root).unwrap();
    assert_eq!(
        nsmap.get_ref(Some("p14")).map(|n| n.uri()),
        Some("http://schemas.microsoft.com/office/powerpoint/2010/main")
    );
    let mc_ignorable = QName::from_parts(
        Some("http://schemas.openxmlformats.org/markup-compatibility/2006"),
        "Ignorable",
    );
    assert_eq!(doc.attr(root, &mc_ignorable).unwrap(), Some("p14"));
    assert_eq!(
        rt(b"<a x='1' xmlns:p='u' p:y='2' xmlns='d'/>"),
        r#"<a xmlns:p="u" xmlns="d" x="1" p:y="2"/>"#
    );
    assert_eq!(
        rt(b"<a><b xmlns:p='u'/><p:c xmlns:p='u'/></a>"),
        r#"<a><b xmlns:p="u"/><p:c xmlns:p="u"/></a>"#
    );
    assert_eq!(
        rt(b"<a xmlns:xml='http://www.w3.org/XML/1998/namespace'/>"),
        "<a/>"
    );
}

#[test]
fn comments_and_pis_kept() {
    assert_eq!(
        rt(b"<?xml version='1.0'?><!--c--><?pi x?><a><!-- x --><?p d?>t<!----></a><!--d-->"),
        "<a><!-- x --><?p d?>t<!----></a>"
    );
    assert_eq!(
        rt(b"<a><?pi ?><?q?><?r  x ?></a>"),
        "<a><?pi ?><?q?><?r x ?></a>"
    );
    let doc = Document::parse(b"<!--c--><?pi x?><a><!-- x -->t</a><!--d-->").unwrap();
    let kinds: Vec<_> = doc.top_level().map(|n| doc.kind(n).unwrap()).collect();
    assert_eq!(
        kinds,
        [
            NodeKind::Comment,
            NodeKind::Pi,
            NodeKind::Element,
            NodeKind::Comment
        ]
    );
    let c = doc.children(doc.root()).unwrap().next().unwrap();
    assert_eq!(doc.kind(c).unwrap(), NodeKind::Comment);
    assert_eq!(doc.text(c).unwrap(), Some(" x "));
    assert_eq!(doc.tail(c).unwrap(), Some("t"));
    assert_err(
        b"<a><!-- a--b --></a>",
        "Double hyphen within comment: <!-- a",
        1,
        10,
    );
    assert_err(
        b"<?p:q x?><a/>",
        "colons are forbidden from PI names 'p:q'",
        1,
        6,
    );
}

#[test]
fn escaping_matches_lxml() {
    assert_eq!(
        rt(b"<a x='&gt;&quot;&#9;&#10;&#13;\t\n\r' y=\"'\"/>"),
        r#"<a x="&gt;&quot;&#9;&#10;&#13;   " y="'"/>"#
    );
    assert_eq!(
        rt(b"<a>&gt;&quot;&apos;&#9;&#13;\t\r\n]]&gt;</a>"),
        "<a>&gt;\"'\t&#13;\t\n]]&gt;</a>"
    );
    assert_eq!(rt(b"<a>&amp;&lt;</a>"), "<a>&amp;&lt;</a>");
    assert_eq!(
        rt("<a b='x\u{85}y'>\u{a0}\u{2028}</a>".as_bytes()),
        "<a b=\"x\u{85}y\">\u{a0}\u{2028}</a>"
    );
    let d = Document::parse(b"<?xml version='1.1'?><a/>").unwrap();
    assert!(
        d.to_bytes()
            .starts_with(b"<?xml version='1.1' encoding='UTF-8' standalone='yes'?>\n")
    );
}

#[test]
fn internal_entities_kept_as_references() {
    assert_eq!(
        rt(b"<!DOCTYPE a [<!ENTITY e 'x'>]><a x='&e;y'>&e;</a>"),
        r#"<a x="&e;y">&e;</a>"#
    );
    let doc = Document::parse(b"<!DOCTYPE a [<!ENTITY e 'x'>]><a x='&e;y'>&e;</a>").unwrap();
    assert_eq!(
        doc.attr(doc.root(), &QName::from_parts(None, "x")).unwrap(),
        Some("xy")
    );
    let e = doc.children(doc.root()).unwrap().next().unwrap();
    assert_eq!(doc.kind(e).unwrap(), NodeKind::Entity);
    assert_eq!(doc.text(e).unwrap(), Some("&e;"));
    assert_eq!(rt(b"<!DOCTYPE a SYSTEM 'x.dtd'><a>&u;</a>"), "<a>&u;</a>");
    assert_eq!(rt(b"<!DOCTYPE a SYSTEM 'x'><a b='&u;'/>"), r#"<a b=""/>"#);
    assert_err(b"<a>&u;</a>", "Entity 'u' not defined", 1, 7);
    assert_err(
        b"<!DOCTYPE a [<!ENTITY e '<b>'>]><a>&e;</a>",
        "Premature end of data in tag b line 1",
        1,
        38,
    );
}

#[test]
fn prolog_and_epilog_are_root_siblings() {
    let doc = Document::parse(b"<!--a--><?p x?><r><c/></r><!--z-->").unwrap();
    let root = doc.root();
    let prev = doc.prev_sibling(root).unwrap().unwrap();
    assert_eq!(doc.kind(prev).unwrap(), NodeKind::Pi);
    let first = doc.prev_sibling(prev).unwrap().unwrap();
    assert_eq!(doc.text(first).unwrap(), Some("a"));
    assert_eq!(doc.prev_sibling(first).unwrap(), None);
    let next = doc.next_sibling(root).unwrap().unwrap();
    assert_eq!(doc.text(next).unwrap(), Some("z"));
    assert_eq!(doc.next_sibling(next).unwrap(), None);
    assert_eq!(doc.parent(next).unwrap(), None);
    let c = doc.children(root).unwrap().next().unwrap();
    assert_eq!(doc.next_sibling(c).unwrap(), None);
    assert_eq!(rt(b"<!--a--><r/><!--z-->"), "<r/>");
}

#[test]
fn entity_nesting_limit_like_libxml2() {
    let chain = |n: usize| {
        let mut d: String = (1..n)
            .map(|i| format!("<!ENTITY e{i} '&e{};'>", i + 1))
            .collect();
        d.push_str(&format!("<!ENTITY e{n} 'x'>"));
        format!("<!DOCTYPE a [{d}]><a>&e1;</a>")
    };
    assert!(Document::parse(chain(19).as_bytes()).is_ok());
    assert_err(
        chain(20).as_bytes(),
        "Maximum entity nesting depth exceeded",
        1,
        6,
    );
    assert_err(
        chain(100_000).as_bytes(),
        "Maximum entity nesting depth exceeded",
        1,
        6,
    );
}

#[test]
fn text_chunks_accumulate() {
    let doc = Document::parse(b"<a>x&amp;y&#65;<b/>p&lt;q<c/></a>").unwrap();
    let root = doc.root();
    assert_eq!(doc.text(root).unwrap(), Some("x&yA"));
    let kids: Vec<_> = doc.children(root).unwrap().collect();
    assert_eq!(doc.tail(kids[0]).unwrap(), Some("p<q"));
    assert_eq!(doc.tail(kids[1]).unwrap(), None);
    assert_eq!(rt(b"<a> &amp; <b/> </a>"), "<a> &amp; <b/> </a>");
}

#[test]
fn multibyte_text_in_entities_does_not_panic() {
    let cases: [&[u8]; 2] = [
        "<!DOCTYPE a [<!ENTITY e1 '<b c=\"é&amp;\"/>'>]><a>&e1;</a>".as_bytes(),
        "<!DOCTYPE a [<!ENTITY e1 '\u{FEFF}&e2;'><!ENTITY e2 'q'>]><a>&e1;</a>".as_bytes(),
    ];
    for xml in cases {
        let out = Document::parse(xml).unwrap().to_bytes();
        assert!(
            out.ends_with(b"<a>&e1;</a>"),
            "{:?}",
            String::from_utf8_lossy(&out)
        );
    }
}

#[test]
fn element_depth_counts_entity_content() {
    let doc = |levels: usize, depth: usize| {
        let inner = format!("{}{}", "<x>".repeat(levels), "</x>".repeat(levels));
        format!(
            "<!DOCTYPE a [<!ENTITY e \"{inner}\">]>{}&e;{}",
            "<a>".repeat(depth),
            "</a>".repeat(depth)
        )
    };
    // libxml2 parses entity content under a fake root, so it costs one level too
    assert!(Document::parse(doc(254, 1).as_bytes()).is_ok());
    let msg = "Excessive depth in document: 256, use XML_PARSE_HUGE option";
    assert_eq!(err(doc(255, 1).as_bytes()).0, msg);
    assert!(Document::parse(doc(245, 10).as_bytes()).is_ok());
    assert_eq!(err(doc(246, 10).as_bytes()).0, msg);
    assert_eq!(err(doc(0, 256).as_bytes()).0, msg);
}

#[test]
fn parameter_entity_errors_report_where_parsing_resumes() {
    assert_err(
        b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '<!ENTITY f \"y\"'> %p1;]><a/>",
        "xmlParseEntityDecl: entity f not terminated",
        1,
        73,
    );
    assert_err(
        b"<!DOCTYPE a [\n<!ENTITY % p1 '&#37;p2;'>\n<!ENTITY % p2 '<!ENTITY f \"y\"'>\n  %p1;]><a/>",
        "xmlParseEntityDecl: entity f not terminated",
        4,
        7,
    );
    assert_err(
        b"<!DOCTYPE a [<!ENTITY % p1 '&#37;p2;'><!ENTITY % p2 '&#37;p1;'> %p1;]><a/>",
        "Detected an entity reference loop",
        1,
        5,
    );
}

#[test]
fn undecodable_bytes_after_the_root() {
    assert_err(
        b"<r/>\xff",
        "Extra content at the end of the document",
        1,
        5,
    );
    assert_err(
        b"<r/><!--c-->\xc3",
        "Extra content at the end of the document",
        1,
        13,
    );
    assert_err(
        b"<r/><!--\xff-->",
        "Invalid bytes in character encoding",
        1,
        9,
    );
    // after an earlier error libxml2 stops at the first non-Misc byte without decoding it
    assert_eq!(
        rt(b"<r><p:s/><b xml:space='z'/></r> \xff"),
        r#"<r><p:s/><b xml:space="z"/></r>"#
    );
}

#[test]
fn incomplete_trailing_sequences_like_iconv() {
    let sjis = b"<?xml version='1.0' encoding='SHIFT_JIS'?>";
    let erred = b"<r><p:s/><b xml:space='z'/></r>";
    // a converter keeps an incomplete tail until the final flush, which earlier errors skip
    assert!(Document::parse(&[&sjis[..], erred, b"\x81"].concat()).is_ok());
    assert_err(
        &[&sjis[..], b"<r/>\x81"].concat(),
        "Invalid bytes in character encoding",
        1,
        47,
    );
    let mut ucs4: Vec<u8> = "<?xml version='1.0' encoding='UCS-4LE'?><r><p:s/></r>"
        .chars()
        .flat_map(|c| (c as u32).to_le_bytes())
        .collect();
    ucs4.extend([0xFF; 4]);
    assert_err(&ucs4, "Invalid bytes in character encoding", 1, 1);
}

const ERRED: &[u8] = b"<r><p:s/><b xml:space='z'/></r>";

#[test]
fn trailing_bytes_as_iconv_classifies_them() {
    let big5 = b"<?xml version='1.0' encoding='BIG5'?>";
    let doc = |tail: &[u8]| [&big5[..], ERRED, tail].concat();
    // 0xA4 starts a character, 0x81 never does, and a control character decodes
    assert!(Document::parse(&doc(b"\xa4")).is_ok());
    assert_err(&doc(b"\x81"), "Invalid bytes in character encoding", 1, 36);
    assert!(Document::parse(&doc(b"\x00")).is_ok());
    assert!(Document::parse(&doc(b"\x1b$")).is_ok());
    assert_err(
        &[&big5[..], b"<r>\x01</r>"].concat(),
        "PCDATA invalid Char value 1",
        1,
        41,
    );
    let gb = b"<?xml version='1.0' encoding='GB18030'?>";
    assert!(Document::parse(&[&gb[..], ERRED, b"\x81\x30\x81"].concat()).is_ok());
    assert!(Document::parse(&[&gb[..], ERRED, b"\x81\x30\xff"].concat()).is_err());
}

#[test]
fn utf16_high_surrogate_tail_after_astral_text() {
    let mut data = vec![0xFF, 0xFE];
    data.extend(
        "<r>\u{1F600}<p:s/><b xml:space='z'/></r>"
            .encode_utf16()
            .flat_map(u16::to_le_bytes),
    );
    data.extend([0x00, 0xD8]);
    assert!(Document::parse(&data).is_ok());
    data.extend([0x41, 0x00]);
    assert_err(&data, "Invalid bytes in character encoding", 1, 1);
}

#[test]
fn invalid_sequence_in_a_later_piece_is_met_only_when_read() {
    let head = b"<?xml version='1.0' encoding='BIG5'?>";
    let doc = |body: &[u8], more: &[u8], blanks: usize| {
        [&head[..], body, more, &b" ".repeat(blanks), b"\x81\x20"].concat()
    };
    let invalid = "Invalid bytes in character encoding";
    // within the first 4000 bytes the encoding switch fails
    assert_err(&doc(ERRED, b"x", 3000), invalid, 1, 36);
    // later, trailing content after an error is never converted
    assert!(Document::parse(&doc(ERRED, b"x", 5000)).is_ok());
    let undefined = "Namespace prefix p on s is not defined";
    assert_err(&doc(ERRED, b"", 5000), undefined, 1, 45);
    let extra = "Extra content at the end of the document";
    assert_err(&doc(b"<r/>", b"x", 5000), extra, 1, 42);
    assert_err(&doc(b"<r/>", b"", 5000), invalid, 1, 4001);
}

#[test]
fn nul_and_other_non_characters_in_markup() {
    let char0 = "Invalid character: Char 0x0 out of allowed range\n";
    assert_err(b"<r>&\x00</r>", char0, 1, 5);
    assert_err(b"<r><a\x00/></r>", char0, 1, 6);
    assert_err(b"<r></r\x00>", char0, 1, 7);
    assert_err(b"<r><?p \x00?></r>", char0, 1, 8);
    assert_err(
        b"<r a='\x00'/>",
        "invalid character in attribute value",
        1,
        7,
    );
    assert_err(
        b"<!DOCTYPE a [<!ENTITY e 'ab\x00c\x01'>]><a/>",
        "invalid character in entity value",
        1,
        27,
    );
    assert_err(
        b"<!DOCTYPE a [<!NOTATION n SYSTEM '\x01u'>]><a/>",
        "Unfinished System or Public ID \" or ' expected",
        1,
        35,
    );
}

#[test]
fn stale_ids_rejected() {
    let doc = Document::parse(b"<a/>").unwrap();
    let bogus = NodeId {
        generation: doc.root().generation + 1,
        ..doc.root()
    };
    assert!(matches!(doc.kind(bogus), Err(Error::Value(m)) if m == "stale node"));
}

fn descendants(doc: &Document, n: NodeId) -> Vec<NodeId> {
    let mut out = vec![n];
    for c in doc.children(n).unwrap() {
        out.extend(descendants(doc, c));
    }
    out
}

/// T30b-xa-07: a thousand DTD-defaulted namespace declarations are checked against a set; the
/// linear scan made 499,500 prefix comparisons.
#[test]
fn defaulted_namespace_declarations_are_not_scanned_quadratically() {
    let defaults: String = (0..1000)
        .map(|i| format!("<!ATTLIST r xmlns:p{i} CDATA 'urn:{i}'>"))
        .collect();
    let xml = format!("<!DOCTYPE r [{defaults}]><r/>");
    super::parse::DEFAULT_SCANS.with(|n| n.set(0));
    let doc = Document::parse(xml.as_bytes()).unwrap();
    assert_eq!(doc.nsmap_lxml(doc.root()).unwrap().len(), 1000);
    let scans = super::parse::DEFAULT_SCANS.with(|n| n.get());
    assert!(scans < 5_000, "{scans} prefix comparisons");
}

/// T33b mutation survivors of `xml/name.rs`: probe scripts/probe_t33b_provenance.py
/// checks the eight quoted forms with CPython 3.13 `repr` on the same strings.
#[test]
fn t33b_names_print_and_key_as_python_does() {
    use super::name::py_repr;
    assert_eq!(py_repr("it's"), "\"it's\"");
    assert_eq!(py_repr("say \"hi\""), "'say \"hi\"'");
    assert_eq!(py_repr("both ' and \""), "'both \\' and \"'");
    assert_eq!(py_repr("a\\b"), "'a\\\\b'");
    assert_eq!(py_repr("line\nbreak\r\t"), "'line\\nbreak\\r\\t'");
    assert_eq!(py_repr("\u{1}\u{7f}"), "'\\x01\\x7f'");
    assert_eq!(py_repr("\u{1f}x\u{20}"), "'\\x1fx '");
    assert_eq!(py_repr("é"), "'é'");

    // Atom formatting and QName static keys below are internal invariants, not Python parity.
    let atom = Atom::new("t33b-printed-atom");
    assert_eq!(format!("{atom:?}"), "\"t33b-printed-atom\"");
    assert_eq!(format!("{atom}"), "t33b-printed-atom");

    let sp = QName::from_prefixed("p:sp").unwrap();
    let uri = "http://schemas.openxmlformats.org/presentationml/2006/main";
    assert_eq!(format!("{sp}"), format!("{{{uri}}}sp"));
    assert_eq!(sp.static_key().unwrap().clark(), format!("{{{uri}}}sp"));
    let bare = QName::try_from_clark("sp").unwrap();
    assert_eq!(bare.static_key().unwrap().clark(), "sp");
    assert!(
        QName::try_from_clark("{urn:t33b-unlisted}never-listed")
            .unwrap()
            .static_key()
            .is_none()
    );
    assert!(
        QName::try_from_clark("t33b-never-listed")
            .unwrap()
            .static_key()
            .is_none()
    );
}

#[test]
fn t33b_attribute_probe_reads_without_interning() {
    assert!(
        QName::attribute_probe("t33b-never-interned")
            .unwrap()
            .is_none()
    );
    assert!(QName::attribute_probe("1x").unwrap().is_none());
    assert!(
        QName::attribute_probe("{urn:t33b-never-interned}x")
            .unwrap()
            .is_none()
    );
    let made = QName::try_from_clark("t33b-now-interned").unwrap();
    assert_eq!(
        QName::attribute_probe("t33b-now-interned").unwrap(),
        Some(made)
    );
    let in_ns = QName::try_from_clark("{urn:t33b-now-interned}t33b-now-interned").unwrap();
    assert_eq!(
        QName::attribute_probe("{urn:t33b-now-interned}t33b-now-interned").unwrap(),
        Some(in_ns)
    );
}

#[test]
fn t33b_a_prefixed_tag_needs_exactly_one_colon() {
    let text = |tag: &str| match QName::from_prefixed(tag) {
        Err(Error::Value(m)) => m,
        other => panic!("{other:?}"),
    };
    assert_eq!(
        text("nocolon"),
        "not enough values to unpack (expected 2, got 1)"
    );
    assert_eq!(text("p:sp:x"), "too many values to unpack (expected 2)");
    assert_eq!(text("a:b:c:d"), "too many values to unpack (expected 2)");
}
