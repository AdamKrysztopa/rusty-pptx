//! Compact JSON for a [`DeckModel`]. Names and nesting are those of the Python classes the
//! binding builds, in the order of their fields, so a typed decoder reads it back.

use std::fmt::Write as _;

use crate::py::PyInt;

use super::budget::{Bounded, MAX_JSON_BYTES};
use super::ctx::FastError;
use super::model::{
    CategoriesModel, CellModel, ChartModel, CorePropsModel, DeckModel, Diagnostic, Moment,
    NotesModel, ParagraphModel, PartModel, PictureModel, PlotModel, RelModel, RowModel, RunModel,
    SeriesModel, ShapeModel, SlideModel, TableModel, TextFrameModel, Underline,
};

impl DeckModel {
    /// Appends the deck as one JSON object. `datetime`s are ISO 8601 strings, `None` is `null`,
    /// a non-finite float is `null`, and a path is an array. Over [`MAX_JSON_BYTES`] it is an
    /// error and `out` is left as it was.
    pub fn write_mirror_json(&self, out: &mut Vec<u8>) -> Result<(), FastError> {
        self.write_mirror_json_within(out, MAX_JSON_BYTES)
    }

    pub(super) fn write_mirror_json_within(
        &self,
        out: &mut Vec<u8>,
        max_bytes: usize,
    ) -> Result<(), FastError> {
        let mut w = Writer {
            out: Bounded::new(out, max_bytes),
            slide_index: 0,
            slide_id: 0,
            path: Vec::new(),
        };
        w.deck(self);
        w.out.finish()
    }
}

struct Writer<'a> {
    out: Bounded<'a>,
    slide_index: i64,
    slide_id: i64,
    path: Vec<u32>,
}

impl Writer<'_> {
    fn raw(&mut self, text: &str) {
        self.out.put(text.as_bytes());
    }

    fn comma(&mut self) {
        if !matches!(self.out.last(), Some(b'{' | b'[')) {
            self.out.push(b',');
        }
    }

    fn open_object(&mut self) {
        self.out.push(b'{');
    }

    fn close_object(&mut self) {
        self.out.push(b'}');
    }

    fn key(&mut self, name: &str) {
        self.comma();
        self.out.push(b'"');
        self.raw(name);
        self.out.put(b"\":");
    }

    fn int(&mut self, value: i64) {
        let _ = write!(self.out, "{value}");
    }

    fn py_int(&mut self, value: &PyInt) {
        match value {
            PyInt::Small(n) => {
                let _ = write!(self.out, "{n}");
            }
            PyInt::Big(digits) => self.raw(digits),
            PyInt::Huge { neg, hex } => {
                let sign = if *neg { "-" } else { "" };
                self.string(&format!("{sign}0x{hex}"));
            }
        }
    }

    fn float(&mut self, value: f64) {
        if value.is_finite() {
            let _ = write!(self.out, "{value:?}");
        } else {
            self.raw("null");
        }
    }

    fn boolean(&mut self, value: bool) {
        self.raw(if value { "true" } else { "false" });
    }

    fn null(&mut self) {
        self.raw("null");
    }

    fn string(&mut self, text: &str) {
        if self.out.over() {
            return;
        }
        self.out.push(b'"');
        let bytes = text.as_bytes();
        let mut start = 0;
        for (i, &b) in bytes.iter().enumerate() {
            let escape: &[u8] = match b {
                b'"' => b"\\\"",
                b'\\' => b"\\\\",
                b'\n' => b"\\n",
                b'\r' => b"\\r",
                b'\t' => b"\\t",
                0x08 => b"\\b",
                0x0c => b"\\f",
                0..=0x1f => {
                    self.out.put(&bytes[start..i]);
                    let _ = write!(self.out, "\\u{b:04x}");
                    start = i + 1;
                    continue;
                }
                _ => continue,
            };
            self.out.put(&bytes[start..i]);
            self.out.put(escape);
            start = i + 1;
        }
        self.out.put(&bytes[start..]);
        self.out.push(b'"');
    }

    fn moment(&mut self, moment: &Moment) {
        let _ = write!(
            self.out,
            "\"{:04}-{:02}-{:02}T{:02}:{:02}:{:02}\"",
            moment.year, moment.month, moment.day, moment.hour, moment.minute, moment.second
        );
    }

    fn array<T>(&mut self, items: &[T], mut each: impl FnMut(&mut Self, usize, &T)) {
        self.out.push(b'[');
        for (i, item) in items.iter().enumerate() {
            if self.out.over() {
                break;
            }
            self.comma();
            each(self, i, item);
        }
        self.out.push(b']');
    }

    fn option<T>(&mut self, value: &Option<T>, each: impl FnOnce(&mut Self, &T)) {
        match value {
            Some(v) => each(self, v),
            None => self.null(),
        }
    }

    fn at(&mut self, step: usize, build: impl FnOnce(&mut Self)) {
        self.path.push(u32::try_from(step).unwrap_or(u32::MAX));
        build(self);
        self.path.pop();
    }

    fn path_array(&mut self, path: &[u32]) {
        self.out.push(b'[');
        for step in path {
            if self.out.over() {
                break;
            }
            self.comma();
            let _ = write!(self.out, "{step}");
        }
        self.out.push(b']');
    }

    fn address(&mut self) {
        self.key("slide_index");
        self.int(self.slide_index);
        self.key("slide_id");
        self.int(self.slide_id);
        self.key("path");
        let path = std::mem::take(&mut self.path);
        self.path_array(&path);
        self.path = path;
    }

    fn deck(&mut self, deck: &DeckModel) {
        self.open_object();
        self.key("schema_version");
        self.int(super::json::SCHEMA_VERSION);
        self.key("slide_width");
        self.option(&deck.slide_width, |w, v| w.int(*v));
        self.key("slide_height");
        self.option(&deck.slide_height, |w, v| w.int(*v));
        self.key("core_properties");
        self.option(&deck.core_properties, |w, v| w.core_properties(v));
        self.key("slides");
        self.array(&deck.slides, |w, _, s| w.slide(s, &deck.parts));
        self.key("parts");
        self.array(&deck.parts, |w, _, p| w.part(p));
        self.key("relationships");
        self.array(&deck.relationships, |w, _, r| w.relationship(r));
        self.key("diagnostics");
        self.array(&deck.diagnostics, |w, _, d| w.diagnostic(d));
        self.key("sections");
        self.array(&deck.sections, |w, _, s| {
            w.open_object();
            w.key("section_id");
            w.option(&s.section_id, |w, v| w.string(v));
            w.key("name");
            w.option(&s.name, |w, v| w.string(v));
            w.key("slide_ids");
            w.array(&s.slide_ids, |w, _, id| w.int(*id));
            w.close_object();
        });
        self.close_object();
    }

    fn core_properties(&mut self, props: &CorePropsModel) {
        self.open_object();
        for (name, value) in [
            ("title", &props.title),
            ("subject", &props.subject),
            ("author", &props.author),
            ("keywords", &props.keywords),
            ("comments", &props.comments),
            ("category", &props.category),
            ("last_modified_by", &props.last_modified_by),
            ("content_status", &props.content_status),
            ("identifier", &props.identifier),
            ("language", &props.language),
            ("version", &props.version),
        ] {
            self.key(name);
            self.string(value);
        }
        self.key("revision");
        self.py_int(&props.revision);
        for (name, value) in [
            ("created", &props.created),
            ("modified", &props.modified),
            ("last_printed", &props.last_printed),
        ] {
            self.key(name);
            self.option(value, |w, m| w.moment(m));
        }
        self.close_object();
    }

    fn part(&mut self, part: &PartModel) {
        self.open_object();
        self.key("partname");
        self.string(&part.partname);
        self.key("content_type");
        self.option(&part.content_type, |w, v| w.string(v));
        self.key("relationships");
        self.array(&part.relationships, |w, _, r| w.relationship(r));
        self.close_object();
    }

    fn relationship(&mut self, rel: &RelModel) {
        self.open_object();
        self.key("r_id");
        self.string(&rel.r_id);
        self.key("reltype");
        self.string(&rel.reltype);
        self.key("target");
        self.string(&rel.target);
        self.key("is_external");
        self.boolean(rel.is_external);
        self.close_object();
    }

    fn diagnostic(&mut self, d: &Diagnostic) {
        self.open_object();
        self.key("code");
        self.string(d.code);
        self.key("message");
        self.string(&d.message);
        self.key("partname");
        self.option(&d.partname, |w, v| w.string(v));
        self.key("slide_index");
        self.option(&d.slide_index, |w, v| w.int(*v));
        self.key("path");
        self.option(&d.path, |w, v| w.path_array(v));
        self.close_object();
    }

    fn slide(&mut self, slide: &SlideModel, parts: &[PartModel]) {
        self.slide_index = slide.index;
        self.slide_id = slide.slide_id;
        self.path.clear();
        self.open_object();
        self.key("index");
        self.int(slide.index);
        self.key("slide_id");
        self.int(slide.slide_id);
        self.key("partname");
        self.string(&slide.partname);
        self.key("name");
        self.string(&slide.name);
        self.key("layout_partname");
        self.option(&slide.layout_partname, |w, v| w.string(v));
        self.key("layout_name");
        self.option(&slide.layout_name, |w, v| w.string(v));
        self.key("shapes");
        self.shapes(&slide.shapes);
        self.key("notes");
        self.option(&slide.notes, |w, n| w.notes(n));
        self.key("relationships");
        let shared = slide
            .part_index
            .and_then(|i| parts.get(i))
            .map_or(&[][..], |p| p.relationships.as_slice());
        self.array(shared, |w, _, r| w.relationship(r));
        self.key("hidden");
        self.boolean(slide.hidden);
        self.close_object();
    }

    fn notes(&mut self, notes: &NotesModel) {
        self.path.clear();
        self.open_object();
        self.key("partname");
        self.string(&notes.partname);
        self.key("text_frame");
        self.option(&notes.text_frame, |w, frame| {
            w.at(notes.placeholder_index as usize, |w| w.text_frame(frame));
        });
        self.close_object();
    }

    fn shapes(&mut self, shapes: &[ShapeModel]) {
        self.array(shapes, |w, i, s| w.at(i, |w| w.shape(s)));
    }

    fn shape(&mut self, shape: &ShapeModel) {
        self.open_object();
        self.address();
        self.key("shape_id");
        self.int(shape.shape_id);
        self.key("name");
        self.string(&shape.name);
        self.key("kind");
        self.string(shape.kind);
        for (name, value) in [
            ("left", &shape.left),
            ("top", &shape.top),
            ("width", &shape.width),
            ("height", &shape.height),
        ] {
            self.key(name);
            self.option(value, |w, v| w.int(*v));
        }
        self.key("rotation");
        self.float(shape.rotation);
        self.key("placeholder");
        self.option(&shape.placeholder, |w, ph| {
            w.open_object();
            w.key("type");
            w.string(ph.ty);
            w.key("idx");
            w.int(ph.idx);
            w.close_object();
        });
        self.key("text_frame");
        self.option(&shape.text_frame, |w, f| w.text_frame(f));
        self.key("table");
        self.option(&shape.table, |w, t| w.table(t));
        self.key("chart");
        self.option(&shape.chart, |w, c| w.chart(c));
        self.key("picture");
        self.option(&shape.picture, |w, p| w.picture(p));
        self.key("shapes");
        self.shapes(&shape.shapes);
        self.key("hidden");
        self.boolean(shape.hidden);
        self.key("alt_text");
        self.option(&shape.alt_text, |w, v| w.string(v));
        self.key("alt_title");
        self.option(&shape.alt_title, |w, v| w.string(v));
        self.close_object();
    }

    fn text_frame(&mut self, frame: &TextFrameModel) {
        self.open_object();
        self.key("paragraphs");
        self.array(&frame.paragraphs, |w, i, p| w.at(i, |w| w.paragraph(p)));
        self.close_object();
    }

    fn paragraph(&mut self, paragraph: &ParagraphModel) {
        self.open_object();
        self.address();
        self.key("level");
        self.int(paragraph.level);
        self.key("text");
        self.string(&paragraph.text);
        self.key("runs");
        self.array(&paragraph.runs, |w, i, r| w.at(i, |w| w.run(r)));
        self.key("bullet");
        self.option(&paragraph.bullet, |w, bullet| {
            w.open_object();
            w.key("kind");
            w.string(bullet.kind);
            w.key("char");
            w.option(&bullet.char, |w, v| w.string(v));
            w.key("scheme");
            w.option(&bullet.scheme, |w, v| w.string(v));
            w.key("start_at");
            w.option(&bullet.start_at, |w, v| w.int(*v));
            w.close_object();
        });
        self.close_object();
    }

    fn run(&mut self, run: &RunModel) {
        self.open_object();
        self.address();
        self.key("text");
        self.string(&run.text);
        self.key("bold");
        self.option(&run.bold, |w, v| w.boolean(*v));
        self.key("italic");
        self.option(&run.italic, |w, v| w.boolean(*v));
        self.key("underline");
        match &run.underline {
            Underline::Absent => self.null(),
            Underline::None => self.boolean(false),
            Underline::Single => self.boolean(true),
            Underline::Other(token) => self.string(token),
        }
        self.key("size");
        self.option(&run.size, |w, v| w.int(*v));
        self.key("font_name");
        self.option(&run.font_name, |w, v| w.string(v));
        self.key("hyperlink");
        self.option(&run.hyperlink, |w, v| w.string(v));
        self.close_object();
    }

    fn table(&mut self, table: &TableModel) {
        self.open_object();
        self.key("column_widths");
        self.array(&table.column_widths, |w, _, v| w.int(*v));
        self.key("rows");
        self.array(&table.rows, |w, i, r| w.at(i, |w| w.row(r)));
        self.close_object();
    }

    fn row(&mut self, row: &RowModel) {
        self.open_object();
        self.key("height");
        self.int(row.height);
        self.key("cells");
        self.array(&row.cells, |w, i, c| w.at(i, |w| w.cell(c)));
        self.close_object();
    }

    fn cell(&mut self, cell: &CellModel) {
        self.open_object();
        self.address();
        self.key("text_frame");
        self.option(&cell.text_frame, |w, f| w.text_frame(f));
        self.key("is_merge_origin");
        self.boolean(cell.is_merge_origin);
        self.key("is_spanned");
        self.boolean(cell.is_spanned);
        self.key("span_height");
        self.int(cell.span_height);
        self.key("span_width");
        self.int(cell.span_width);
        self.close_object();
    }

    fn picture(&mut self, picture: &PictureModel) {
        self.open_object();
        self.key("r_id");
        self.option(&picture.r_id, |w, v| w.string(v));
        self.key("partname");
        self.option(&picture.partname, |w, v| w.string(v));
        self.key("content_type");
        self.option(&picture.content_type, |w, v| w.string(v));
        self.close_object();
    }

    fn chart(&mut self, chart: &ChartModel) {
        self.open_object();
        self.key("partname");
        self.string(&chart.partname);
        self.key("chart_type");
        self.option(&chart.chart_type, |w, v| w.string(v));
        self.key("plots");
        self.array(&chart.plots, |w, i, p| w.at(i, |w| w.plot(p)));
        self.key("title");
        self.option(&chart.title, |w, v| w.string(v));
        self.close_object();
    }

    fn plot(&mut self, plot: &PlotModel) {
        self.open_object();
        self.address();
        self.key("kind");
        self.string(plot.kind);
        self.key("categories");
        self.categories(&plot.categories);
        self.key("series");
        self.array(&plot.series, |w, i, s| w.at(i, |w| w.series(s)));
        self.close_object();
    }

    fn categories(&mut self, categories: &CategoriesModel) {
        self.open_object();
        self.key("labels");
        self.array(&categories.labels, |w, _, l| w.string(l));
        self.key("depth");
        self.int(categories.depth);
        self.key("flattened_labels");
        self.array(&categories.flattened_labels, |w, _, row| {
            w.array(row, |w, _, l| w.string(l));
        });
        self.close_object();
    }

    fn numbers(&mut self, values: &[Option<f64>]) {
        self.array(values, |w, _, v| match v {
            Some(v) => w.float(*v),
            None => w.null(),
        });
    }

    fn series(&mut self, series: &SeriesModel) {
        self.open_object();
        self.address();
        self.key("name");
        self.string(&series.name);
        self.key("index");
        self.int(series.index);
        self.key("values");
        self.numbers(&series.values);
        self.key("x_values");
        self.option(&series.x_values, |w, v| w.numbers(v));
        self.key("bubble_sizes");
        self.option(&series.bubble_sizes, |w, v| w.numbers(v));
        self.close_object();
    }
}
