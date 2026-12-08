//! The plain-Rust shape of a parsed deck. No Python and no node ids: everything a binding needs
//! is owned here.

use std::sync::Arc;

pub use crate::coreprops::Moment;
pub use crate::py::PyInt;

#[derive(Debug, Default, PartialEq)]
pub struct DeckModel {
    pub slide_width: Option<i64>,
    pub slide_height: Option<i64>,
    pub core_properties: Option<CorePropsModel>,
    pub slides: Vec<SlideModel>,
    pub parts: Vec<PartModel>,
    pub relationships: Vec<RelModel>,
    pub diagnostics: Vec<Diagnostic>,
    pub sections: Vec<SectionModel>,
}

#[derive(Debug, PartialEq)]
pub struct SectionModel {
    pub section_id: Option<String>,
    pub name: Option<String>,
    pub slide_ids: Vec<i64>,
}

#[derive(Debug, PartialEq)]
pub struct CorePropsModel {
    pub title: String,
    pub subject: String,
    pub author: String,
    pub keywords: String,
    pub comments: String,
    pub category: String,
    pub last_modified_by: String,
    pub content_status: String,
    pub identifier: String,
    pub language: String,
    pub version: String,
    pub revision: PyInt,
    pub created: Option<Moment>,
    pub modified: Option<Moment>,
    pub last_printed: Option<Moment>,
}

/// What `inventory` summarises of a deck; every list is sorted as its field says.
#[derive(Debug, Default, PartialEq)]
pub struct InventoryModel {
    pub slide_count: i64,
    pub slide_width: Option<i64>,
    pub slide_height: Option<i64>,
    pub layouts_used: Vec<(String, String)>,
    pub fonts_used: Vec<String>,
    pub shape_counts: Vec<(&'static str, i64)>,
    pub media: Vec<MediaItemModel>,
    pub external_links: Vec<String>,
    pub has_notes_count: i64,
}

/// A media part of the package and how it is stored.
#[derive(Clone, Debug, PartialEq)]
pub struct MediaItemModel {
    pub partname: String,
    pub content_type: Option<String>,
    pub compressed_size: u64,
    pub stored_size: u64,
    pub output_name: Option<String>,
}

#[derive(Debug, PartialEq)]
pub struct PartModel {
    pub partname: String,
    pub content_type: Option<String>,
    pub relationships: Vec<RelModel>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct RelModel {
    pub r_id: String,
    pub reltype: String,
    pub target: String,
    pub is_external: bool,
}

#[derive(Debug, PartialEq)]
pub struct SlideModel {
    pub index: i64,
    pub slide_id: i64,
    pub partname: String,
    pub name: String,
    pub layout_partname: Option<String>,
    pub layout_name: Option<String>,
    pub shapes: Vec<ShapeModel>,
    pub notes: Option<NotesModel>,
    /// Index into `DeckModel::parts` of the slide's own part, whose relationships the slide shares.
    pub part_index: Option<usize>,
    pub hidden: bool,
}

#[derive(Debug, PartialEq)]
pub struct NotesModel {
    pub partname: String,
    pub text_frame: Option<TextFrameModel>,
    /// Whether the placeholder has a `p:txBody` in the file. `text_frame` holds an empty frame
    /// when it has none, as python-pptx's read creates one; the text and Markdown exports must
    /// tell the two apart.
    pub frame_in_source: bool,
    /// Index of the notes placeholder among the notes slide's shapes: the first path step of the
    /// frame's paragraphs.
    pub placeholder_index: u32,
    /// The placeholder's own `cNvPr/@hidden`.
    pub hidden: bool,
}

#[derive(Debug, PartialEq)]
pub struct ShapeModel {
    pub shape_id: i64,
    pub name: String,
    pub kind: &'static str,
    pub left: Option<i64>,
    pub top: Option<i64>,
    pub width: Option<i64>,
    pub height: Option<i64>,
    pub rotation: f64,
    pub placeholder: Option<PlaceholderModel>,
    pub text_frame: Option<TextFrameModel>,
    pub table: Option<TableModel>,
    pub chart: Option<ChartModel>,
    pub picture: Option<PictureModel>,
    pub shapes: Vec<ShapeModel>,
    pub hidden: bool,
    pub alt_text: Option<String>,
    pub alt_title: Option<String>,
}

#[derive(Debug, PartialEq)]
pub struct PlaceholderModel {
    pub ty: &'static str,
    pub idx: i64,
}

#[derive(Debug, Default, PartialEq)]
pub struct TextFrameModel {
    pub paragraphs: Vec<ParagraphModel>,
}

/// What a paragraph's content children are, in document order.
#[derive(Debug, PartialEq)]
pub enum Span {
    Run(usize),
    Break,
    Field(String),
}

#[derive(Debug, Default, PartialEq)]
pub struct ParagraphModel {
    pub level: i64,
    pub text: String,
    pub runs: Vec<RunModel>,
    pub spans: Vec<Span>,
    /// The marker PowerPoint shows before the paragraph; `None` when it shows none.
    pub bullet: Option<Arc<BulletModel>>,
}

#[derive(Debug, PartialEq, Eq, Hash)]
pub struct BulletModel {
    /// `char`, `autonum` or `blip`.
    pub kind: &'static str,
    pub char: Option<String>,
    pub scheme: Option<String>,
    pub start_at: Option<i64>,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub enum Underline {
    #[default]
    Absent,
    None,
    Single,
    Other(String),
}

#[derive(Debug, Default, PartialEq)]
pub struct RunModel {
    pub text: String,
    pub bold: Option<bool>,
    pub italic: Option<bool>,
    pub underline: Underline,
    pub size: Option<i64>,
    pub font_name: Option<String>,
    pub hyperlink: Option<String>,
}

#[derive(Debug, Default, PartialEq)]
pub struct TableModel {
    pub column_widths: Vec<i64>,
    pub rows: Vec<RowModel>,
}

#[derive(Debug, Default, PartialEq)]
pub struct RowModel {
    pub height: i64,
    pub cells: Vec<CellModel>,
}

#[derive(Debug, Default, PartialEq)]
pub struct CellModel {
    pub text_frame: Option<TextFrameModel>,
    pub is_merge_origin: bool,
    pub is_spanned: bool,
    pub span_height: i64,
    pub span_width: i64,
}

#[derive(Debug, Default, PartialEq)]
pub struct PictureModel {
    pub r_id: Option<String>,
    pub partname: Option<String>,
    pub content_type: Option<String>,
}

#[derive(Debug, Default, PartialEq)]
pub struct ChartModel {
    pub partname: String,
    pub chart_type: Option<&'static str>,
    pub plots: Vec<PlotModel>,
    /// One allocation per distinct title: many frames may name one chart part.
    pub title: Option<Arc<str>>,
}

#[derive(Debug, PartialEq)]
pub struct PlotModel {
    pub kind: &'static str,
    pub categories: CategoriesModel,
    pub series: Vec<SeriesModel>,
}

#[derive(Debug, Default, PartialEq)]
pub struct CategoriesModel {
    pub labels: Vec<String>,
    pub depth: i64,
    pub flattened_labels: Vec<Vec<String>>,
}

#[derive(Debug, Default, PartialEq)]
pub struct SeriesModel {
    pub name: String,
    pub index: i64,
    pub values: Vec<Option<f64>>,
    pub x_values: Option<Vec<Option<f64>>>,
    pub bubble_sizes: Option<Vec<Option<f64>>>,
}

/// Every `Diagnostic::code` a parse can report.
pub const DIAGNOSTIC_CODES: [&str; 16] = [
    "bad-int",
    "bad-length",
    "bad-enum",
    "dangling-rel",
    "missing-part",
    "chart-unknown-plot",
    "chart-bad-number",
    "chart-x-not-numeric",
    "chart-multilevel-dropped",
    "chart-malformed",
    "notes-unreadable",
    "section-dangling-slide",
    "section-duplicate-slide",
    "bad-level",
    "bullet-conflict",
    "style-unreadable",
];

#[derive(Clone, Debug, PartialEq)]
pub struct Diagnostic {
    pub code: &'static str,
    pub message: String,
    pub partname: Option<String>,
    pub slide_index: Option<i64>,
    pub path: Option<Vec<u32>>,
}
