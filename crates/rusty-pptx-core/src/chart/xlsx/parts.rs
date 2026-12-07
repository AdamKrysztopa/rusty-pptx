//! XML members and package layout of XlsxWriter 3.3.1's `Workbook.close()` for one
//! worksheet. Static members come from `templates/xlsx/`, extracted from real
//! XlsxWriter output by `scripts/gen_xlsx_templates.py`.

use std::collections::HashMap;
use std::fmt::Write;
use std::sync::OnceLock;

use super::formula::is_py_space;
use super::num::{push_g16, push_u64};
use super::url::UrlKind;
use super::zip::{Level, Member, deflate, write_zip};
use super::{CellData, FormatId, NumFormat, URL_FORMAT, Workbook, push_col_name};
use crate::error::Result;

macro_rules! template {
    ($name:literal) => {
        include_bytes!(concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/templates/xlsx/",
            $name
        ))
    };
}

const THEME: &[u8] = template!("theme1.xml");
const APP: &[u8] = template!("app.xml");
const WORKBOOK: &[u8] = template!("workbook.xml");
const ROOT_RELS: &[u8] = template!("root.rels");
const METADATA: &[u8] = template!("metadata.xml");
const CORE: &str = match std::str::from_utf8(template!("core.xml")) {
    Ok(s) => s,
    Err(_) => panic!("core.xml template is not UTF-8"),
};
const CONTENT_TYPES: [&[u8]; 4] = [
    template!("content_types.xml"),
    template!("content_types_ss.xml"),
    template!("content_types_md.xml"),
    template!("content_types_ss_md.xml"),
];
const WORKBOOK_RELS: [&[u8]; 4] = [
    template!("workbook.xml.rels"),
    template!("workbook_ss.xml.rels"),
    template!("workbook_md.xml.rels"),
    template!("workbook_ss_md.xml.rels"),
];

const DECL: &str = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n";

struct Static {
    theme: Member,
    app: Member,
    workbook: Member,
    root_rels: Member,
    metadata: Member,
    core_default: Member,
    styles_empty: Member,
    styles_general: Member,
    content_types: [Member; 4],
    workbook_rels: [Member; 4],
}

fn build_statics() -> Result<Static> {
    let small = |t: &[u8]| deflate(t, Level::Small);
    let four = |ts: [&[u8]; 4]| -> Result<[Member; 4]> {
        Ok([small(ts[0])?, small(ts[1])?, small(ts[2])?, small(ts[3])?])
    };
    let mut workbook = Workbook::new();
    let general = workbook.add_format(NumFormat::default());
    Ok(Static {
        theme: small(THEME)?,
        app: small(APP)?,
        workbook: small(WORKBOOK)?,
        root_rels: small(ROOT_RELS)?,
        metadata: small(METADATA)?,
        core_default: small(core_xml(super::DEFAULT_CREATED).as_bytes())?,
        styles_empty: deflate(styles_xml(&mut workbook, &[])?.as_bytes(), Level::Fast)?,
        styles_general: deflate(
            styles_xml(&mut workbook, &[general])?.as_bytes(),
            Level::Fast,
        )?,
        content_types: four(CONTENT_TYPES)?,
        workbook_rels: four(WORKBOOK_RELS)?,
    })
}

fn statics() -> Result<&'static Static> {
    static CACHE: OnceLock<Static> = OnceLock::new();
    if let Some(st) = CACHE.get() {
        return Ok(st);
    }
    let built = build_statics()?;
    Ok(CACHE.get_or_init(|| built))
}

pub(crate) fn core_xml(created: &str) -> String {
    CORE.replace("@CREATED@", &escape_data(created))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::xlsx::Value;
    use crate::xml::counting::live;

    fn write_with_format(format: &str) {
        let mut workbook = Workbook::new();
        let format = workbook.add_format(NumFormat::text(format));
        workbook
            .write(0, 0, Value::Number(1.25), Some(format))
            .unwrap();
        drop(workbook.into_xlsx().unwrap());
    }

    #[test]
    fn custom_workbook_styles_are_released_after_writing() {
        // Warm the compressor and canned workbook members before counting live bytes.
        write_with_format("General");
        let baseline = live();
        for format in ["0.0000", "0%"] {
            write_with_format(format);
            assert_eq!(live(), baseline, "retained bytes after writing {format}");
        }
    }
}

fn escape_data(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    push_data(&mut out, s);
    out
}

/// `XMLwriter._escape_data`.
fn push_data(out: &mut String, s: &str) {
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            c => out.push(c),
        }
    }
}

/// `XMLwriter._escape_attributes`.
fn push_attr(out: &mut String, s: &str) {
    for c in s.chars() {
        match c {
            '&' => out.push_str("&amp;"),
            '"' => out.push_str("&quot;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '\n' => out.push_str("&#xA;"),
            c => out.push(c),
        }
    }
}

/// `XMLwriter._escape_control_characters`.
fn escape_control(s: &str) -> String {
    let b = s.as_bytes();
    let mut out = String::with_capacity(s.len());
    let mut i = 0;
    let mut last = 0;
    while i < b.len() {
        if b[i] == b'_'
            && b.len() >= i + 7
            && b[i + 1] == b'x'
            && b[i + 2..i + 6].iter().all(u8::is_ascii_hexdigit)
            && b[i + 6] == b'_'
        {
            out.push_str(&s[last..i]);
            out.push_str("_x005F");
            out.push_str(&s[i..i + 7]);
            i += 7;
            last = i;
        } else {
            i += 1;
        }
    }
    out.push_str(&s[last..]);
    if !out
        .chars()
        .any(|c| matches!(c, '\0'..='\u{8}' | '\u{b}'..='\u{1f}' | '\u{fffe}' | '\u{ffff}'))
    {
        return out;
    }
    let mut escaped = String::with_capacity(out.len() + 16);
    for c in out.chars() {
        match c {
            '\0'..='\u{8}' | '\u{b}'..='\u{1f}' => {
                let _ = write!(escaped, "_x{:04X}_", c as u32);
            }
            '\u{fffe}' => escaped.push_str("_xFFFE_"),
            '\u{ffff}' => escaped.push_str("_xFFFF_"),
            c => escaped.push(c),
        }
    }
    escaped
}

fn preserve_whitespace(s: &str) -> bool {
    s.chars().next().is_some_and(is_py_space) || s.chars().next_back().is_some_and(is_py_space)
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
enum XfKey<'a> {
    Url,
    Num(&'a str),
}

struct Styles<'a> {
    by_format: Vec<Option<u32>>,
    by_key: HashMap<XfKey<'a>, u32>,
    /// Owner format of each user XF (cellXfs index 1..).
    owners: Vec<FormatId>,
}

impl<'a> Styles<'a> {
    fn xf_index(&mut self, formats: &'a [Option<NumFormat>], id: FormatId) -> u32 {
        if let Some(i) = self.by_format[id.0] {
            return i;
        }
        let key = match &formats[id.0] {
            None => XfKey::Url,
            Some(nf) => XfKey::Num(nf.key()),
        };
        let index = match self.by_key.get(&key) {
            Some(&i) => i,
            None => {
                let i = self.by_key.len() as u32 + 1;
                self.by_key.insert(key, i);
                self.owners.push(id);
                i
            }
        };
        self.by_format[id.0] = Some(index);
        index
    }
}

fn push_cell_ref(out: &mut String, row: u32, col: u32) {
    push_col_name(out, col);
    push_u64(out, u64::from(row) + 1);
}

fn sheet_xml<'a>(wb: &'a Workbook, styles: &mut Styles<'a>) -> (String, Vec<String>) {
    let mut order: Vec<usize> = (0..wb.cells.len()).collect();
    order.sort_by_key(|&i| (wb.cells[i].row, wb.cells[i].col));
    let mut cells: Vec<usize> = Vec::with_capacity(order.len());
    for i in order {
        match cells.last() {
            Some(&j)
                if (wb.cells[j].row, wb.cells[j].col) == (wb.cells[i].row, wb.cells[i].col) =>
            {
                *cells.last_mut().expect("non-empty") = i;
            }
            _ => cells.push(i),
        }
    }

    let mut out = String::with_capacity(512 + cells.len() * 40);
    out.push_str(DECL);
    out.push_str(
        "<worksheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" \
         xmlns:r=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships\">",
    );
    out.push_str("<dimension ref=\"");
    match wb.dims {
        None => out.push_str("A1"),
        Some(d) => {
            push_cell_ref(&mut out, d.row_min, d.col_min);
            if d.row_min != d.row_max || d.col_min != d.col_max {
                out.push(':');
                push_cell_ref(&mut out, d.row_max, d.col_max);
            }
        }
    }
    out.push_str("\"/>");
    out.push_str(
        "<sheetViews><sheetView tabSelected=\"1\" workbookViewId=\"0\"/></sheetViews>\
         <sheetFormatPr defaultRowHeight=\"15\"/>",
    );
    if !wb.col_widths.is_empty() {
        out.push_str("<cols>");
        let mut iter = wb.col_widths.iter().peekable();
        while let Some((&first, &px)) = iter.next() {
            let mut last = first;
            while let Some(&(&c, &p)) = iter.peek() {
                if c == last + 1 && p == px {
                    last = c;
                    iter.next();
                } else {
                    break;
                }
            }
            let char_width = f64::from(px * 256 / super::MAX_DIGIT_WIDTH) / 256.0;
            out.push_str("<col min=\"");
            push_u64(&mut out, u64::from(first) + 1);
            out.push_str("\" max=\"");
            push_u64(&mut out, u64::from(last) + 1);
            out.push_str("\" width=\"");
            push_g16(&mut out, char_width);
            out.push('"');
            if px != 64 {
                out.push_str(" customWidth=\"1\"");
            }
            out.push_str("/>");
        }
        out.push_str("</cols>");
    }

    match wb.dims {
        None => out.push_str("<sheetData/>"),
        Some(_) => {
            out.push_str("<sheetData>");
            let blocks = cells.last().map_or(0, |&i| wb.cells[i].row / 16 + 1);
            let mut spans: Vec<(u32, u32)> = vec![(u32::MAX, 0); blocks as usize];
            for &i in &cells {
                let c = &wb.cells[i];
                let s = &mut spans[(c.row / 16) as usize];
                *s = (s.0.min(c.col), s.1.max(c.col));
            }
            let mut k = 0;
            while k < cells.len() {
                let row = wb.cells[cells[k]].row;
                let (lo, hi) = spans[(row / 16) as usize];
                out.push_str("<row r=\"");
                push_u64(&mut out, u64::from(row) + 1);
                out.push_str("\" spans=\"");
                push_u64(&mut out, u64::from(lo) + 1);
                out.push(':');
                push_u64(&mut out, u64::from(hi) + 1);
                out.push_str("\">");
                while k < cells.len() && wb.cells[cells[k]].row == row {
                    let c = &wb.cells[cells[k]];
                    out.push_str("<c r=\"");
                    push_cell_ref(&mut out, c.row, c.col);
                    out.push('"');
                    if let Some(f) = c.format {
                        let xf = styles.xf_index(&wb.formats, f);
                        out.push_str(" s=\"");
                        push_u64(&mut out, u64::from(xf));
                        out.push('"');
                    }
                    match &c.data {
                        CellData::NumberText(text) => {
                            out.push_str("><v>");
                            out.push_str(text);
                            out.push_str("</v></c>");
                        }
                        CellData::Number(n) => {
                            out.push_str("><v>");
                            push_g16(&mut out, *n);
                            out.push_str("</v></c>");
                        }
                        CellData::String(idx) => {
                            out.push_str(" t=\"s\"><v>");
                            push_u64(&mut out, u64::from(*idx));
                            out.push_str("</v></c>");
                        }
                        CellData::Formula(f) => {
                            out.push_str("><f>");
                            push_data(&mut out, f);
                            out.push_str("</f><v>0</v></c>");
                        }
                        CellData::ArrayFormula { formula, dynamic } => {
                            if *dynamic {
                                out.push_str(" cm=\"1\"");
                            }
                            out.push_str("><f t=\"array\" ref=\"");
                            push_cell_ref(&mut out, c.row, c.col);
                            out.push_str("\">");
                            push_data(&mut out, &escape_control(formula));
                            out.push_str("</f><v>0</v></c>");
                        }
                        CellData::Blank => out.push_str("/>"),
                        CellData::Boolean(b) => {
                            let _ = write!(out, " t=\"b\"><v>{}</v></c>", u8::from(*b));
                        }
                    }
                    k += 1;
                }
                out.push_str("</row>");
            }
            out.push_str("</sheetData>");
        }
    }

    let mut targets = Vec::new();
    if !wb.hyperlinks.is_empty() {
        let mut links: Vec<_> = wb.hyperlinks.iter().collect();
        links.sort_unstable_by_key(|(pos, _)| **pos);
        out.push_str("<hyperlinks>");
        for ((row, col), url) in links {
            let is_object_link = !cells
                .binary_search_by_key(&(*row, *col), |&i| (wb.cells[i].row, wb.cells[i].col))
                .is_ok_and(|k| matches!(wb.cells[cells[k]].data, CellData::String(_)));
            out.push_str("<hyperlink ref=\"");
            push_cell_ref(&mut out, *row, *col);
            out.push('"');
            if url.kind == UrlKind::Internal {
                out.push_str(" location=\"");
                push_attr(&mut out, &url.link);
                out.push('"');
                if !url.tip.is_empty() {
                    out.push_str(" tooltip=\"");
                    push_attr(&mut out, &url.tip);
                    out.push('"');
                }
                out.push_str(" display=\"");
                push_attr(&mut out, &url.text);
                out.push_str("\"/>");
                continue;
            }
            targets.push(url.relationship_link.clone());
            let _ = write!(out, " r:id=\"rId{}\"", targets.len());
            if !url.anchor.is_empty() {
                out.push_str(" location=\"");
                push_attr(&mut out, &url.anchor);
                out.push('"');
            }
            if !url.tip.is_empty() {
                out.push_str(" tooltip=\"");
                push_attr(&mut out, &url.tip);
                out.push('"');
            }
            if is_object_link {
                out.push_str(" display=\"");
                push_attr(&mut out, &url.text);
                out.push('"');
            }
            out.push_str("/>");
        }
        out.push_str("</hyperlinks>");
    }
    out.push_str(
        "<pageMargins left=\"0.7\" right=\"0.7\" top=\"0.75\" bottom=\"0.75\" header=\"0.3\" \
         footer=\"0.3\"/></worksheet>",
    );
    (out, targets)
}

fn sheet_rels_xml(targets: &[String]) -> String {
    let mut out = String::with_capacity(160 + targets.len() * 180);
    out.push_str(DECL);
    out.push_str(
        "<Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">",
    );
    for (i, target) in targets.iter().enumerate() {
        let _ = write!(
            out,
            "<Relationship Id=\"rId{}\" Type=\"http://schemas.openxmlformats.org/\
             officeDocument/2006/relationships/hyperlink\" Target=\"",
            i + 1
        );
        push_attr(&mut out, target);
        out.push_str("\" TargetMode=\"External\"/>");
    }
    out.push_str("</Relationships>");
    out
}

fn shared_strings_xml(wb: &Workbook) -> String {
    let mut out = String::with_capacity(160 + wb.sst.strings.len() * 24);
    out.push_str(DECL);
    let _ = write!(
        out,
        "<sst xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\" \
         count=\"{}\" uniqueCount=\"{}\">",
        wb.sst.count,
        wb.sst.strings.len()
    );
    for s in &wb.sst.strings {
        let s = escape_control(s);
        if s.starts_with("<r>") && s.ends_with("</r>") {
            out.push_str("<si>");
            out.push_str(&s);
            out.push_str("</si>");
        } else if preserve_whitespace(&s) {
            out.push_str("<si><t xml:space=\"preserve\">");
            push_data(&mut out, &s);
            out.push_str("</t></si>");
        } else {
            out.push_str("<si><t>");
            push_data(&mut out, &s);
            out.push_str("</t></si>");
        }
    }
    out.push_str("</sst>");
    out
}

const DEFAULT_FONT: &str = "<font><sz val=\"11\"/><color theme=\"1\"/><name val=\"Calibri\"/>\
<family val=\"2\"/><scheme val=\"minor\"/></font>";
const HYPERLINK_FONT: &str = "<font><u/><sz val=\"11\"/><color theme=\"10\"/>\
<name val=\"Calibri\"/><family val=\"2\"/></font>";

fn styles_xml(wb: &mut Workbook, owners: &[FormatId]) -> Result<String> {
    let mut num_fmt_ids = Vec::with_capacity(owners.len());
    let mut custom: Vec<String> = Vec::new();
    let mut has_hyperlink = false;
    for &id in owners {
        let slot = &mut wb.formats[id.0];
        let fmt_id: String = match slot {
            None => {
                has_hyperlink = true;
                "0".to_owned()
            }
            Some(NumFormat::Text(s)) if s == "0" => "1".to_owned(),
            Some(NumFormat::Text(s)) if s == "General" => "0".to_owned(),
            Some(NumFormat::Text(s)) => match custom.iter().position(|c| c == s) {
                Some(p) => (164 + p).to_string(),
                None => {
                    custom.push(s.clone());
                    (163 + custom.len()).to_string()
                }
            },
            Some(NumFormat::Index { index, .. }) if index == "0" => "1".to_owned(),
            Some(NumFormat::Index { index, .. }) => index.clone(),
            Some(NumFormat::Invalid { .. }) => {
                let Some(NumFormat::Invalid { error, .. }) = slot.take() else {
                    unreachable!()
                };
                return Err(error);
            }
        };
        num_fmt_ids.push(fmt_id);
    }

    let mut out = String::with_capacity(1200 + owners.len() * 90);
    out.push_str(DECL);
    out.push_str(
        "<styleSheet xmlns=\"http://schemas.openxmlformats.org/spreadsheetml/2006/main\">",
    );
    if !custom.is_empty() {
        let _ = write!(out, "<numFmts count=\"{}\">", custom.len());
        for (i, code) in custom.iter().enumerate() {
            let _ = write!(out, "<numFmt numFmtId=\"{}\" formatCode=\"", 164 + i);
            push_attr(&mut out, code);
            out.push_str("\"/>");
        }
        out.push_str("</numFmts>");
    }
    let _ = write!(out, "<fonts count=\"{}\">", 1 + u8::from(has_hyperlink));
    out.push_str(DEFAULT_FONT);
    if has_hyperlink {
        out.push_str(HYPERLINK_FONT);
    }
    out.push_str(
        "</fonts><fills count=\"2\"><fill><patternFill patternType=\"none\"/></fill><fill>\
         <patternFill patternType=\"gray125\"/></fill></fills><borders count=\"1\"><border>\
         <left/><right/><top/><bottom/><diagonal/></border></borders>",
    );
    if has_hyperlink {
        out.push_str(
            "<cellStyleXfs count=\"2\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" \
             borderId=\"0\"/><xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" \
             applyNumberFormat=\"0\" applyFill=\"0\" applyBorder=\"0\" applyAlignment=\"0\" \
             applyProtection=\"0\"><alignment vertical=\"top\"/><protection locked=\"0\"/>\
             </xf></cellStyleXfs>",
        );
    } else {
        out.push_str(
            "<cellStyleXfs count=\"1\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" \
             borderId=\"0\"/></cellStyleXfs>",
        );
    }
    let _ = write!(
        out,
        "<cellXfs count=\"{}\"><xf numFmtId=\"0\" fontId=\"0\" fillId=\"0\" borderId=\"0\" \
         xfId=\"0\"/>",
        owners.len() + 1
    );
    for (&id, fmt_id) in owners.iter().zip(&num_fmt_ids) {
        if id == URL_FORMAT {
            out.push_str(
                "<xf numFmtId=\"0\" fontId=\"1\" fillId=\"0\" borderId=\"0\" xfId=\"1\" \
                 applyAlignment=\"1\" applyProtection=\"1\"/>",
            );
        } else {
            let _ = write!(
                out,
                "<xf numFmtId=\"{fmt_id}\" fontId=\"0\" fillId=\"0\" borderId=\"0\" xfId=\"0\""
            );
            if fmt_id != "0" && !fmt_id.starts_with('-') {
                out.push_str(" applyNumberFormat=\"1\"");
            }
            out.push_str("/>");
        }
    }
    out.push_str("</cellXfs>");
    if has_hyperlink {
        out.push_str(
            "<cellStyles count=\"2\"><cellStyle name=\"Hyperlink\" xfId=\"1\" builtinId=\"8\"/>",
        );
    } else {
        out.push_str("<cellStyles count=\"1\">");
    }
    out.push_str(
        "<cellStyle name=\"Normal\" xfId=\"0\" builtinId=\"0\"/></cellStyles><dxfs count=\"0\"/>\
         <tableStyles count=\"0\" defaultTableStyle=\"TableStyleMedium9\" \
         defaultPivotStyle=\"PivotStyleLight16\"/></styleSheet>",
    );
    Ok(out)
}

pub(crate) fn package(mut wb: Workbook) -> Result<Vec<u8>> {
    let (sheet, targets, owners) = {
        let mut styles = Styles {
            by_format: vec![None; wb.formats.len()],
            by_key: HashMap::new(),
            owners: Vec::new(),
        };
        let (sheet, targets) = sheet_xml(&wb, &mut styles);
        (sheet, targets, styles.owners)
    };
    let st = statics()?;
    // Keep only canned styles across workbooks. Custom format text belongs to this write.
    let cached_styles = match owners.as_slice() {
        [] => Some(&st.styles_empty),
        [id] if matches!(&wb.formats[id.0], Some(NumFormat::Text(s)) if s == "General") => {
            Some(&st.styles_general)
        }
        _ => None,
    };
    let styles_xml = cached_styles
        .is_none()
        .then(|| styles_xml(&mut wb, &owners))
        .transpose()?;
    let has_strings = wb.sst.count > 0;
    let variant = usize::from(has_strings) + 2 * usize::from(wb.has_dynamic_arrays);
    let sheet = deflate(sheet.as_bytes(), Level::Fast)?;
    let dynamic_styles = styles_xml
        .map(|xml| deflate(xml.as_bytes(), Level::Fast))
        .transpose()?;
    let styles = cached_styles
        .or(dynamic_styles.as_ref())
        .expect("uncached styles were generated above");
    let strings = has_strings
        .then(|| deflate(shared_strings_xml(&wb).as_bytes(), Level::Fast))
        .transpose()?;
    let sheet_rels = (!targets.is_empty())
        .then(|| deflate(sheet_rels_xml(&targets).as_bytes(), Level::Fast))
        .transpose()?;
    let core_custom = (wb.created != super::DEFAULT_CREATED)
        .then(|| deflate(core_xml(&wb.created).as_bytes(), Level::Fast))
        .transpose()?;

    let mut members: Vec<(&str, &Member)> = Vec::with_capacity(12);
    members.push(("[Content_Types].xml", &st.content_types[variant]));
    members.push(("_rels/.rels", &st.root_rels));
    members.push(("xl/_rels/workbook.xml.rels", &st.workbook_rels[variant]));
    members.push(("xl/worksheets/sheet1.xml", &sheet));
    members.push(("xl/workbook.xml", &st.workbook));
    if let Some(m) = &strings {
        members.push(("xl/sharedStrings.xml", m));
    }
    members.push(("xl/styles.xml", styles));
    members.push(("xl/theme/theme1.xml", &st.theme));
    if let Some(m) = &sheet_rels {
        members.push(("xl/worksheets/_rels/sheet1.xml.rels", m));
    }
    members.push((
        "docProps/core.xml",
        core_custom.as_ref().unwrap_or(&st.core_default),
    ));
    members.push(("docProps/app.xml", &st.app));
    if wb.has_dynamic_arrays {
        members.push(("xl/metadata.xml", &st.metadata));
    }
    write_zip(&members)
}
