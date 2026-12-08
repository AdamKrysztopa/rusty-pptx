//! The FAST tree as JSON, written straight from the model in the key order of the Python classes.

use std::fmt::Write as _;

use super::budget::{Bounded, MAX_JSON_BYTES};
use super::ctx::FastError;
use super::model::{
    CategoriesModel, CellModel, ChartModel, CorePropsModel, DeckModel, Diagnostic, Moment,
    NotesModel, ParagraphModel, PictureModel, PlotModel, PyInt, RelModel, RowModel, RunModel,
    SeriesModel, ShapeModel, SlideModel, TableModel, TextFrameModel, Underline,
};

pub const SCHEMA_VERSION: i64 = 1;

/// The deepest indent step `indent` may ask for.
pub const MAX_INDENT: usize = 32;

impl DeckModel {
    /// Compact JSON: no whitespace, no BOM, no final newline.
    pub fn write_json(&self, out: &mut Vec<u8>) -> Result<(), FastError> {
        self.write_json_indented(out, None)
    }

    /// `None` is compact; `Some(n)` puts every element on its own line, `n` spaces per level.
    /// Over [`MAX_JSON_BYTES`] it is an error and `out` is left as it was.
    pub fn write_json_indented(
        &self,
        out: &mut Vec<u8>,
        indent: Option<usize>,
    ) -> Result<(), FastError> {
        self.write_json_within(out, indent, MAX_JSON_BYTES)
    }

    pub(super) fn write_json_within(
        &self,
        out: &mut Vec<u8>,
        indent: Option<usize>,
        max_bytes: usize,
    ) -> Result<(), FastError> {
        let mut emit = Emit {
            w: Json {
                out: Bounded::new(out, max_bytes),
                indent,
                level: 0,
                empty: true,
            },
            slide_index: 0,
            slide_id: 0,
            path: Vec::new(),
        };
        emit.deck(self);
        emit.w.out.finish()
    }
}

struct Json<'a> {
    out: Bounded<'a>,
    indent: Option<usize>,
    level: usize,
    /// Nothing written yet in the innermost open container.
    empty: bool,
}

impl Json<'_> {
    fn newline(&mut self) {
        if let Some(step) = self.indent {
            self.out.push(b'\n');
            self.out.spaces(step * self.level);
        }
    }

    fn open(&mut self, bracket: u8) {
        self.out.push(bracket);
        self.level += 1;
        self.empty = true;
    }

    fn close(&mut self, bracket: u8) {
        self.level -= 1;
        if !self.empty {
            self.newline();
        }
        self.out.push(bracket);
        self.empty = false;
    }

    /// The separator that precedes the next element or key.
    fn next(&mut self) {
        if !self.empty {
            self.out.push(b',');
        }
        self.newline();
        self.empty = false;
    }

    fn key(&mut self, name: &str) {
        self.next();
        self.string(name);
        self.out.push(b':');
        if self.indent.is_some() {
            self.out.push(b' ');
        }
    }

    fn string(&mut self, text: &str) {
        if self.out.over() {
            return;
        }
        self.out.push(b'"');
        let bytes = text.as_bytes();
        let mut plain = 0;
        for (at, &b) in bytes.iter().enumerate() {
            let escape: &[u8] = match b {
                b'"' => b"\\\"",
                b'\\' => b"\\\\",
                b'\n' => b"\\n",
                b'\r' => b"\\r",
                b'\t' => b"\\t",
                0x08 => b"\\b",
                0x0c => b"\\f",
                0..=0x1f => b"",
                _ => continue,
            };
            self.out.put(&bytes[plain..at]);
            plain = at + 1;
            if escape.is_empty() {
                let _ = write!(self.out, "\\u{b:04x}");
            } else {
                self.out.put(escape);
            }
        }
        self.out.put(&bytes[plain..]);
        self.out.push(b'"');
    }

    fn raw(&mut self, text: &str) {
        self.out.put(text.as_bytes());
    }

    fn int(&mut self, v: i64) {
        self.raw(&v.to_string());
    }

    fn boolean(&mut self, v: bool) {
        self.raw(if v { "true" } else { "false" });
    }

    fn null(&mut self) {
        self.raw("null");
    }

    /// The shortest text that reads back as the same `f64`, always with a `.` or an exponent so
    /// that it stays a float; a value JSON cannot hold is `null`.
    fn float(&mut self, v: f64) {
        if v.is_finite() {
            let _ = write!(self.out, "{v:?}");
        } else {
            self.null();
        }
    }

    fn opt_string(&mut self, v: Option<&str>) {
        match v {
            Some(s) => self.string(s),
            None => self.null(),
        }
    }

    fn opt_int(&mut self, v: Option<i64>) {
        match v {
            Some(n) => self.int(n),
            None => self.null(),
        }
    }

    fn opt_bool(&mut self, v: Option<bool>) {
        match v {
            Some(b) => self.boolean(b),
            None => self.null(),
        }
    }

    fn opt_float(&mut self, v: Option<f64>) {
        match v {
            Some(f) => self.float(f),
            None => self.null(),
        }
    }

    fn py_int(&mut self, v: &PyInt) {
        match v {
            PyInt::Small(n) => self.raw(&n.to_string()),
            PyInt::Big(digits) => self.raw(digits),
            PyInt::Huge { neg, hex } => {
                let sign = if *neg { "-" } else { "" };
                self.string(&format!("{sign}0x{hex}"));
            }
        }
    }

    fn moment(&mut self, v: Option<Moment>) {
        match v {
            Some(m) => self.string(&format!(
                "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}",
                m.year, m.month, m.day, m.hour, m.minute, m.second
            )),
            None => self.null(),
        }
    }

    fn numbers(&mut self, values: &[Option<f64>]) {
        self.open(b'[');
        for v in values {
            if self.out.over() {
                break;
            }
            self.next();
            self.opt_float(*v);
        }
        self.close(b']');
    }

    fn path(&mut self, steps: &[u32]) {
        self.open(b'[');
        for step in steps {
            if self.out.over() {
                break;
            }
            self.next();
            self.int(i64::from(*step));
        }
        self.close(b']');
    }
}

struct Emit<'a> {
    w: Json<'a>,
    slide_index: i64,
    slide_id: i64,
    path: Vec<u32>,
}

impl Emit<'_> {
    fn object(&mut self, class: &str) {
        self.w.open(b'{');
        self.w.key("_");
        self.w.string(class);
    }

    fn end_object(&mut self) {
        self.w.close(b'}');
    }

    fn addr(&mut self) {
        self.w.key("slide_index");
        self.w.int(self.slide_index);
        self.w.key("slide_id");
        self.w.int(self.slide_id);
        self.w.key("path");
        let steps = std::mem::take(&mut self.path);
        self.w.path(&steps);
        self.path = steps;
    }

    fn at<R>(&mut self, step: usize, f: impl FnOnce(&mut Self) -> R) -> R {
        self.path.push(u32::try_from(step).unwrap_or(u32::MAX));
        let out = f(self);
        self.path.pop();
        out
    }

    fn list<T>(&mut self, items: &[T], mut each: impl FnMut(&mut Self, usize, &T)) {
        self.w.open(b'[');
        for (i, item) in items.iter().enumerate() {
            if self.w.out.over() {
                break;
            }
            self.w.next();
            each(self, i, item);
        }
        self.w.close(b']');
    }

    fn deck(&mut self, deck: &DeckModel) {
        self.object("Deck");
        self.w.key("schema_version");
        self.w.int(SCHEMA_VERSION);
        self.w.key("slide_width");
        self.w.opt_int(deck.slide_width);
        self.w.key("slide_height");
        self.w.opt_int(deck.slide_height);
        self.w.key("core_properties");
        match &deck.core_properties {
            Some(props) => self.core_properties(props),
            None => self.w.null(),
        }
        self.w.key("slides");
        self.list(&deck.slides, |e, _, slide| e.slide(slide, deck));
        self.w.key("parts");
        self.list(&deck.parts, |e, _, part| {
            e.object("Part");
            e.w.key("partname");
            e.w.string(&part.partname);
            e.w.key("content_type");
            e.w.opt_string(part.content_type.as_deref());
            e.w.key("relationships");
            e.relationships(&part.relationships);
            e.end_object();
        });
        self.w.key("relationships");
        self.relationships(&deck.relationships);
        self.w.key("diagnostics");
        self.list(&deck.diagnostics, |e, _, d| e.diagnostic(d));
        self.w.key("sections");
        self.list(&deck.sections, |e, _, s| {
            e.object("Section");
            e.w.key("section_id");
            e.w.opt_string(s.section_id.as_deref());
            e.w.key("name");
            e.w.opt_string(s.name.as_deref());
            e.w.key("slide_ids");
            e.list(&s.slide_ids, |e, _, id| e.w.int(*id));
            e.end_object();
        });
        self.end_object();
    }

    fn core_properties(&mut self, p: &CorePropsModel) {
        self.object("CoreProperties");
        for (name, value) in [
            ("title", &p.title),
            ("subject", &p.subject),
            ("author", &p.author),
            ("keywords", &p.keywords),
            ("comments", &p.comments),
            ("category", &p.category),
            ("last_modified_by", &p.last_modified_by),
            ("content_status", &p.content_status),
            ("identifier", &p.identifier),
            ("language", &p.language),
            ("version", &p.version),
        ] {
            self.w.key(name);
            self.w.string(value);
        }
        self.w.key("revision");
        self.w.py_int(&p.revision);
        self.w.key("created");
        self.w.moment(p.created);
        self.w.key("modified");
        self.w.moment(p.modified);
        self.w.key("last_printed");
        self.w.moment(p.last_printed);
        self.end_object();
    }

    fn relationships(&mut self, rels: &[RelModel]) {
        self.list(rels, |e, _, rel| {
            e.object("Relationship");
            e.w.key("r_id");
            e.w.string(&rel.r_id);
            e.w.key("reltype");
            e.w.string(&rel.reltype);
            e.w.key("target");
            e.w.string(&rel.target);
            e.w.key("is_external");
            e.w.boolean(rel.is_external);
            e.end_object();
        });
    }

    fn diagnostic(&mut self, d: &Diagnostic) {
        self.object("Diagnostic");
        self.w.key("code");
        self.w.string(d.code);
        self.w.key("message");
        self.w.string(&d.message);
        self.w.key("partname");
        self.w.opt_string(d.partname.as_deref());
        self.w.key("slide_index");
        self.w.opt_int(d.slide_index);
        self.w.key("path");
        match &d.path {
            Some(steps) => self.w.path(steps),
            None => self.w.null(),
        }
        self.end_object();
    }

    fn slide(&mut self, slide: &SlideModel, deck: &DeckModel) {
        self.slide_index = slide.index;
        self.slide_id = slide.slide_id;
        self.path.clear();
        self.object("Slide");
        self.w.key("index");
        self.w.int(slide.index);
        self.w.key("slide_id");
        self.w.int(slide.slide_id);
        self.w.key("partname");
        self.w.string(&slide.partname);
        self.w.key("name");
        self.w.string(&slide.name);
        self.w.key("layout_partname");
        self.w.opt_string(slide.layout_partname.as_deref());
        self.w.key("layout_name");
        self.w.opt_string(slide.layout_name.as_deref());
        self.w.key("shapes");
        self.shapes(&slide.shapes);
        self.w.key("notes");
        match &slide.notes {
            Some(notes) => self.notes(notes),
            None => self.w.null(),
        }
        self.w.key("relationships");
        let shared = slide
            .part_index
            .and_then(|i| deck.parts.get(i))
            .map_or(&[][..], |part| part.relationships.as_slice());
        self.relationships(shared);
        self.w.key("hidden");
        self.w.boolean(slide.hidden);
        self.end_object();
    }

    fn notes(&mut self, notes: &NotesModel) {
        self.path.clear();
        self.object("Notes");
        self.w.key("partname");
        self.w.string(&notes.partname);
        self.w.key("text_frame");
        match &notes.text_frame {
            Some(frame) => self.at(notes.placeholder_index as usize, |e| e.text_frame(frame)),
            None => self.w.null(),
        }
        self.end_object();
    }

    fn shapes(&mut self, shapes: &[ShapeModel]) {
        self.list(shapes, |e, i, shape| e.at(i, |e| e.shape(shape)));
    }

    fn shape(&mut self, shape: &ShapeModel) {
        self.object("Shape");
        self.addr();
        self.w.key("shape_id");
        self.w.int(shape.shape_id);
        self.w.key("name");
        self.w.string(&shape.name);
        self.w.key("kind");
        self.w.string(shape.kind);
        self.w.key("left");
        self.w.opt_int(shape.left);
        self.w.key("top");
        self.w.opt_int(shape.top);
        self.w.key("width");
        self.w.opt_int(shape.width);
        self.w.key("height");
        self.w.opt_int(shape.height);
        self.w.key("rotation");
        self.w.float(shape.rotation);
        self.w.key("placeholder");
        match &shape.placeholder {
            Some(ph) => {
                self.object("Placeholder");
                self.w.key("type");
                self.w.string(ph.ty);
                self.w.key("idx");
                self.w.int(ph.idx);
                self.end_object();
            }
            None => self.w.null(),
        }
        self.w.key("text_frame");
        match &shape.text_frame {
            Some(frame) => self.text_frame(frame),
            None => self.w.null(),
        }
        self.w.key("table");
        match &shape.table {
            Some(table) => self.table(table),
            None => self.w.null(),
        }
        self.w.key("chart");
        match &shape.chart {
            Some(chart) => self.chart(chart),
            None => self.w.null(),
        }
        self.w.key("picture");
        match &shape.picture {
            Some(picture) => self.picture(picture),
            None => self.w.null(),
        }
        self.w.key("shapes");
        self.shapes(&shape.shapes);
        self.w.key("hidden");
        self.w.boolean(shape.hidden);
        self.w.key("alt_text");
        self.w.opt_string(shape.alt_text.as_deref());
        self.w.key("alt_title");
        self.w.opt_string(shape.alt_title.as_deref());
        self.end_object();
    }

    fn text_frame(&mut self, frame: &TextFrameModel) {
        self.object("TextFrame");
        self.w.key("paragraphs");
        self.list(&frame.paragraphs, |e, i, p| e.at(i, |e| e.paragraph(p)));
        self.end_object();
    }

    fn paragraph(&mut self, p: &ParagraphModel) {
        self.object("Paragraph");
        self.addr();
        self.w.key("level");
        self.w.int(p.level);
        self.w.key("text");
        self.w.string(&p.text);
        self.w.key("runs");
        self.list(&p.runs, |e, i, run| e.at(i, |e| e.run(run)));
        self.w.key("bullet");
        match &p.bullet {
            Some(bullet) => {
                self.object("Bullet");
                self.w.key("kind");
                self.w.string(bullet.kind);
                self.w.key("char");
                self.w.opt_string(bullet.char.as_deref());
                self.w.key("scheme");
                self.w.opt_string(bullet.scheme.as_deref());
                self.w.key("start_at");
                self.w.opt_int(bullet.start_at);
                self.end_object();
            }
            None => self.w.null(),
        }
        self.end_object();
    }

    fn run(&mut self, run: &RunModel) {
        self.object("Run");
        self.addr();
        self.w.key("text");
        self.w.string(&run.text);
        self.w.key("bold");
        self.w.opt_bool(run.bold);
        self.w.key("italic");
        self.w.opt_bool(run.italic);
        self.w.key("underline");
        match &run.underline {
            Underline::Absent => self.w.null(),
            Underline::None => self.w.boolean(false),
            Underline::Single => self.w.boolean(true),
            Underline::Other(token) => self.w.string(token),
        }
        self.w.key("size");
        self.w.opt_int(run.size);
        self.w.key("font_name");
        self.w.opt_string(run.font_name.as_deref());
        self.w.key("hyperlink");
        self.w.opt_string(run.hyperlink.as_deref());
        self.end_object();
    }

    fn table(&mut self, table: &TableModel) {
        self.object("Table");
        self.w.key("column_widths");
        self.list(&table.column_widths, |e, _, width| e.w.int(*width));
        self.w.key("rows");
        self.list(&table.rows, |e, i, row| e.at(i, |e| e.row(row)));
        self.end_object();
    }

    fn row(&mut self, row: &RowModel) {
        self.object("Row");
        self.w.key("height");
        self.w.int(row.height);
        self.w.key("cells");
        self.list(&row.cells, |e, i, cell| e.at(i, |e| e.cell(cell)));
        self.end_object();
    }

    fn cell(&mut self, cell: &CellModel) {
        self.object("Cell");
        self.addr();
        self.w.key("text_frame");
        match &cell.text_frame {
            Some(frame) => self.text_frame(frame),
            None => self.w.null(),
        }
        self.w.key("is_merge_origin");
        self.w.boolean(cell.is_merge_origin);
        self.w.key("is_spanned");
        self.w.boolean(cell.is_spanned);
        self.w.key("span_height");
        self.w.int(cell.span_height);
        self.w.key("span_width");
        self.w.int(cell.span_width);
        self.end_object();
    }

    fn picture(&mut self, picture: &PictureModel) {
        self.object("Picture");
        self.w.key("r_id");
        self.w.opt_string(picture.r_id.as_deref());
        self.w.key("partname");
        self.w.opt_string(picture.partname.as_deref());
        self.w.key("content_type");
        self.w.opt_string(picture.content_type.as_deref());
        self.end_object();
    }

    fn chart(&mut self, chart: &ChartModel) {
        self.object("Chart");
        self.w.key("partname");
        self.w.string(&chart.partname);
        self.w.key("chart_type");
        self.w.opt_string(chart.chart_type);
        self.w.key("plots");
        self.list(&chart.plots, |e, i, plot| e.at(i, |e| e.plot(plot)));
        self.w.key("title");
        self.w.opt_string(chart.title.as_deref());
        self.end_object();
    }

    fn plot(&mut self, plot: &PlotModel) {
        self.object("Plot");
        self.addr();
        self.w.key("kind");
        self.w.string(plot.kind);
        self.w.key("categories");
        self.categories(&plot.categories);
        self.w.key("series");
        self.list(&plot.series, |e, i, series| e.at(i, |e| e.series(series)));
        self.end_object();
    }

    fn categories(&mut self, c: &CategoriesModel) {
        self.object("Categories");
        self.w.key("labels");
        self.list(&c.labels, |e, _, label| e.w.string(label));
        self.w.key("depth");
        self.w.int(c.depth);
        self.w.key("flattened_labels");
        self.list(&c.flattened_labels, |e, _, row| {
            e.list(row, |e, _, label| e.w.string(label));
        });
        self.end_object();
    }

    fn series(&mut self, s: &SeriesModel) {
        self.object("Series");
        self.addr();
        self.w.key("name");
        self.w.string(&s.name);
        self.w.key("index");
        self.w.int(s.index);
        self.w.key("values");
        self.w.numbers(&s.values);
        self.w.key("x_values");
        match &s.x_values {
            Some(values) => self.w.numbers(values),
            None => self.w.null(),
        }
        self.w.key("bubble_sizes");
        match &s.bubble_sizes {
            Some(values) => self.w.numbers(values),
            None => self.w.null(),
        }
        self.end_object();
    }
}
