pub mod axis;
pub mod category;
#[allow(clippy::module_inception)]
pub mod chart;
pub mod data;
pub mod datalabel;
pub mod format;
pub mod legend;
pub mod lexical;
pub mod marker;
pub mod oxml_axis;
pub mod oxml_chart;
pub mod oxml_datalabel;
pub mod oxml_dispatch;
pub mod oxml_marker;
pub mod oxml_series;
pub mod oxml_templates_generated;
pub mod oxml_title;
pub mod part;
pub mod plot;
pub mod point;
pub mod rewriter;
pub mod series;
pub mod title;
pub mod workbook;
pub mod xlsx;
pub mod xmlwriter;

/// The value type of the generated attribute setters, under the name L2 code uses.
pub use crate::oxml::pyval::PyVal as Arg;
