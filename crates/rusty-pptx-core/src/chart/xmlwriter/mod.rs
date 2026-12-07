//! The chart XML writers (`pptx/chart/xmlwriter.py`).
//!
//! `templates_generated.rs` and `sites_generated.rs` are written by `scripts/gen_chart_templates.py`
//! from the pristine upstream source: every template string, and every place a writer touches the
//! chart data. `chart.rs` and `series.rs` port the control flow branch for branch.

pub mod chart;
pub mod series;
pub mod sites_generated;
pub mod templates_generated;

#[cfg(test)]
pub(crate) mod tests;

/// The first line every chart part written by upstream starts with.
pub const XML_DECLARATION: &str = "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>\n";

use crate::chart::data::ChartSource;
use crate::enums::{IntEnum, XlChartType};
use crate::error::Result;

/// The eight chart writer classes of `xmlwriter.py`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum WriterKind {
    Area,
    Bar,
    Bubble,
    Doughnut,
    Line,
    Pie,
    Radar,
    Xy,
}

/// `ChartXmlWriter`'s lookup (xmlwriter.py:20-50): the writer of a chart type value, `None` for
/// the 44 types upstream has no writer for.
pub fn writer_kind(chart_type_value: i64) -> Option<WriterKind> {
    use WriterKind as W;
    use XlChartType as X;
    Some(match XlChartType::from_value(chart_type_value)? {
        X::Area | X::AreaStacked | X::AreaStacked100 => W::Area,
        X::BarClustered | X::BarStacked | X::BarStacked100 => W::Bar,
        X::ColumnClustered | X::ColumnStacked | X::ColumnStacked100 => W::Bar,
        X::Bubble | X::BubbleThreeDEffect => W::Bubble,
        X::Doughnut | X::DoughnutExploded => W::Doughnut,
        X::Line
        | X::LineMarkers
        | X::LineMarkersStacked
        | X::LineMarkersStacked100
        | X::LineStacked
        | X::LineStacked100 => W::Line,
        X::Pie | X::PieExploded => W::Pie,
        X::Radar | X::RadarFilled | X::RadarMarkers => W::Radar,
        X::XyScatter
        | X::XyScatterLines
        | X::XyScatterLinesNoMarkers
        | X::XyScatterSmooth
        | X::XyScatterSmoothNoMarkers => W::Xy,
        _ => return None,
    })
}

/// `writer.xml`: the whole chart part for `chart_type_value`, reading the chart data through `src`.
pub fn write<S: ChartSource + ?Sized>(
    kind: WriterKind,
    chart_type_value: i64,
    src: &mut S,
) -> Result<Vec<u8>> {
    chart::write(kind, chart_type_value, src)
}
