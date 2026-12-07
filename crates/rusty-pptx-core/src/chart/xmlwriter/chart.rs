//! The eight chart writers (`_AreaChartXmlWriter` .. `_BubbleChartXmlWriter`, xmlwriter.py:287-1361).
//!
//! The control flow is upstream's, member for member (`bar_grouping_xml` is `_grouping_xml`, ...);
//! a slot's value is computed where upstream's dict literal computes it, so the data reads come in
//! upstream's order.

use super::series::{self, Flavor};
use super::templates_generated as t;
use crate::chart::data::{Attr, ChartSource, Obj, SeriesWriter, Text};
use crate::chart::rewriter::{Fragment, RewriteKind};
use crate::enums::{IntEnum, PptxEnum, XlChartType};
use crate::error::{Error, Result};

fn chart_type(value: i64) -> Result<XlChartType> {
    XlChartType::from_value(value)
        .ok_or_else(|| Error::NotImplemented(format!("no writer member for chart type {value}")))
}

fn no(member: &str, ct: XlChartType) -> Error {
    Error::NotImplemented(format!(
        "no {member}() for chart type {} ({})",
        ct.name(),
        ct.value()
    ))
}

/// `_ser_xml` owns the current series writer until return or unwind.
fn series_xml<S: ChartSource + ?Sized>(
    src: &mut S,
    render: impl FnOnce(&mut S) -> Result<Vec<u8>>,
) -> Result<Vec<u8>> {
    src.series_xml_frame(true);
    let mut result = render(src);
    src.leave_series_xml(result.as_mut().err());
    result
}

/// `for series in self._chart_data:`, each iteration appending its `<c:ser>`.
fn each_series<S: ChartSource + ?Sized>(
    src: &mut S,
    kind: RewriteKind,
    mut one: impl FnMut(&mut S, Obj, SeriesWriter, &mut Vec<u8>) -> Result<()>,
) -> Result<Vec<u8>> {
    series_xml(src, |src| {
        let root = src.root();
        let it = src.iter(root)?;
        let mut xml = Vec::new();
        series::for_each(src, it, |src, series| {
            let writer = src.series_writer(kind, Some(series))?;
            one(src, series, writer, &mut xml)
        })?;
        Ok(xml)
    })
}

enum FragmentValue {
    Native(Text),
    Custom(Obj),
}

impl FragmentValue {
    fn read<S: ChartSource + ?Sized>(
        src: &mut S,
        writer: SeriesWriter,
        fragment: Fragment,
    ) -> Result<Self> {
        let data = match writer {
            SeriesWriter::Native(data) => data,
            SeriesWriter::Custom => {
                return src.custom_series_fragment(fragment).map(Self::Custom);
            }
        };
        let text = match fragment {
            Fragment::Tx => series::tx(src, data, Flavor::Text),
            Fragment::Cat => series::cat(src, data, false, Flavor::Text),
            Fragment::Val => series::val(src, data, Flavor::Text),
            Fragment::XVal => series::x_val(src, data, Flavor::Text),
            Fragment::YVal => series::y_val(src, data, Flavor::Text),
            Fragment::BubbleSize => series::bubble_size(src, data, Flavor::Text),
        };
        text.map(Self::Native)
    }

    fn format<S: ChartSource + ?Sized>(self, src: &mut S) -> Result<Text> {
        match self {
            Self::Native(text) => Ok(text),
            Self::Custom(value) => src.format(value),
        }
    }
}

struct Common {
    idx: Text,
    order: Text,
    tx: Text,
}

/// `{ser_idx}`, `{ser_order}` and `tx_xml` of a series dict, formatting the two indexes last.
fn start<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    writer: SeriesWriter,
) -> Result<(Obj, Obj, FragmentValue)> {
    let idx = src.attr(series, Attr::SeriesIndex)?;
    let order = src.attr(series, Attr::SeriesIndex)?;
    let tx = FragmentValue::read(src, writer, Fragment::Tx)?;
    Ok((idx, order, tx))
}

fn finish<S: ChartSource + ?Sized>(
    src: &mut S,
    idx: Obj,
    order: Obj,
    tx: FragmentValue,
) -> Result<Common> {
    Ok(Common {
        idx: src.format(idx)?,
        order: src.format(order)?,
        tx: tx.format(src)?,
    })
}

struct CatSer {
    common: Common,
    cat: Text,
    val: Text,
}

fn cat_ser<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    writer: SeriesWriter,
) -> Result<CatSer> {
    let (idx, order, tx) = start(src, series, writer)?;
    let cat = FragmentValue::read(src, writer, Fragment::Cat)?;
    let val = FragmentValue::read(src, writer, Fragment::Val)?;
    Ok(CatSer {
        common: finish(src, idx, order, tx)?,
        cat: cat.format(src)?,
        val: val.format(src)?,
    })
}

/// `categories = self._chart_data.categories; if categories.are_dates:` and, for dates, `{nf}`.
fn date_axis_format<S: ChartSource + ?Sized>(src: &mut S) -> Result<Option<Text>> {
    series::framed(src, 1, |src| {
        let root = src.root();
        let categories = src.attr(root, Attr::ChartDataCategories)?;
        let are_dates = src.attr(categories, Attr::CategoriesAreDates)?;
        if !src.truth(are_dates)? {
            return Ok(None);
        }
        let nf = src.attr(categories, Attr::CategoriesNumberFormat)?;
        Ok(Some(src.format(nf)?))
    })
}

pub(super) fn area<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    let grouping = match ct {
        XlChartType::Area => &b"standard"[..],
        XlChartType::AreaStacked => b"stacked",
        XlChartType::AreaStacked100 => b"percentStacked",
        _ => return Err(no("_grouping_xml", ct)),
    };
    let mut grouping_xml = Vec::new();
    t::area_grouping_xml(&mut grouping_xml, grouping);
    let ser_xml = each_series(src, RewriteKind::Category, |src, series, writer, xml| {
        let s = cat_ser(src, series, writer)?;
        t::area_ser_xml(
            xml,
            &s.common.idx,
            &s.common.order,
            &s.common.tx,
            &s.cat,
            &s.val,
        );
        Ok(())
    })?;
    let mut cat_ax_xml = Vec::new();
    match date_axis_format(src)? {
        Some(nf) => t::area_cat_ax_xml_0(&mut cat_ax_xml, &nf),
        None => cat_ax_xml.extend_from_slice(t::AREA_CAT_AX_XML_1),
    }
    let mut out = Vec::new();
    t::area_xml(&mut out, &grouping_xml, &ser_xml, &cat_ax_xml);
    Ok(out)
}

pub(super) fn bar<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    use XlChartType as X;
    let bar_dir_xml = match ct {
        X::BarClustered | X::BarStacked | X::BarStacked100 => t::BAR_BAR_DIR_XML_0,
        X::ColumnClustered | X::ColumnStacked | X::ColumnStacked100 => t::BAR_BAR_DIR_XML_1,
        _ => return Err(no("_barDir_xml", ct)),
    };
    let grouping_xml = match ct {
        X::BarClustered | X::ColumnClustered => t::BAR_GROUPING_XML_0,
        X::BarStacked | X::ColumnStacked => t::BAR_GROUPING_XML_1,
        X::BarStacked100 | X::ColumnStacked100 => t::BAR_GROUPING_XML_2,
        _ => return Err(no("_grouping_xml", ct)),
    };
    let ser_xml = each_series(src, RewriteKind::Category, |src, series, writer, xml| {
        let s = cat_ser(src, series, writer)?;
        t::bar_ser_xml(
            xml,
            &s.common.idx,
            &s.common.order,
            &s.common.tx,
            &s.cat,
            &s.val,
        );
        Ok(())
    })?;
    let overlap_xml = match ct {
        X::BarStacked | X::BarStacked100 | X::ColumnStacked | X::ColumnStacked100 => {
            t::BAR_OVERLAP_XML
        }
        _ => b"",
    };
    let (cat_ax_pos, val_ax_pos) = match ct {
        X::BarClustered | X::BarStacked | X::BarStacked100 => (&b"l"[..], &b"b"[..]),
        _ => (&b"b"[..], &b"l"[..]),
    };
    let mut cat_ax_xml = Vec::new();
    match date_axis_format(src)? {
        Some(nf) => t::bar_cat_ax_xml_0(&mut cat_ax_xml, cat_ax_pos, &nf),
        None => t::bar_cat_ax_xml_1(&mut cat_ax_xml, cat_ax_pos),
    }
    let mut out = Vec::new();
    t::bar_xml(
        &mut out,
        bar_dir_xml,
        grouping_xml,
        &ser_xml,
        overlap_xml,
        &cat_ax_xml,
        val_ax_pos,
    );
    Ok(out)
}

pub(super) fn doughnut<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    let ser_xml = each_series(src, RewriteKind::Category, |src, series, writer, xml| {
        let (idx, order, tx) = start(src, series, writer)?;
        let explosion_xml = if src.exploded(ct == XlChartType::DoughnutExploded)? {
            t::DOUGHNUT_EXPLOSION_XML
        } else {
            b""
        };
        let cat = FragmentValue::read(src, writer, Fragment::Cat)?;
        let val = FragmentValue::read(src, writer, Fragment::Val)?;
        let common = finish(src, idx, order, tx)?;
        t::doughnut_ser_xml(
            xml,
            &common.idx,
            &common.order,
            &common.tx,
            explosion_xml,
            &cat.format(src)?,
            &val.format(src)?,
        );
        Ok(())
    })?;
    let mut out = Vec::new();
    t::doughnut_xml(&mut out, &ser_xml);
    Ok(out)
}

pub(super) fn line<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    use XlChartType as X;
    let grouping_xml = match ct {
        X::Line | X::LineMarkers => t::LINE_GROUPING_XML_0,
        X::LineStacked | X::LineMarkersStacked => t::LINE_GROUPING_XML_1,
        X::LineStacked100 | X::LineMarkersStacked100 => t::LINE_GROUPING_XML_2,
        _ => return Err(no("_grouping_xml", ct)),
    };
    let ser_xml = each_series(src, RewriteKind::Category, |src, series, writer, xml| {
        let s = cat_ser(src, series, writer)?;
        let marker_xml = match ct {
            X::Line | X::LineStacked | X::LineStacked100 => t::LINE_MARKER_XML,
            _ => b"",
        };
        t::line_ser_xml(
            xml,
            &s.common.idx,
            &s.common.order,
            &s.common.tx,
            marker_xml,
            &s.cat,
            &s.val,
        );
        Ok(())
    })?;
    let mut cat_ax_xml = Vec::new();
    match date_axis_format(src)? {
        Some(nf) => t::line_cat_ax_xml_0(&mut cat_ax_xml, &nf),
        None => cat_ax_xml.extend_from_slice(t::LINE_CAT_AX_XML_1),
    }
    let mut out = Vec::new();
    t::line_xml(&mut out, grouping_xml, &ser_xml, &cat_ax_xml);
    Ok(out)
}

pub(super) fn pie<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    let ser_xml = series_xml(src, |src| {
        let writer = src.series_writer(RewriteKind::Category, None)?;
        let tx = FragmentValue::read(src, writer, Fragment::Tx)?;
        let explosion_xml = if src.exploded(ct == XlChartType::PieExploded)? {
            t::PIE_EXPLOSION_XML
        } else {
            b""
        };
        let cat = FragmentValue::read(src, writer, Fragment::Cat)?;
        let val = FragmentValue::read(src, writer, Fragment::Val)?;
        let mut xml = Vec::new();
        t::pie_ser_xml(
            &mut xml,
            &tx.format(src)?,
            explosion_xml,
            &cat.format(src)?,
            &val.format(src)?,
        );
        Ok(xml)
    })?;
    let mut out = Vec::new();
    t::pie_xml(&mut out, &ser_xml);
    Ok(out)
}

pub(super) fn radar<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    let radar_style = if ct == XlChartType::RadarFilled {
        &b"filled"[..]
    } else {
        b"marker"
    };
    let ser_xml = each_series(src, RewriteKind::Category, |src, series, writer, xml| {
        let s = cat_ser(src, series, writer)?;
        let marker_xml = if ct == XlChartType::Radar {
            t::RADAR_MARKER_XML
        } else {
            b""
        };
        t::radar_ser_xml(
            xml,
            &s.common.idx,
            &s.common.order,
            &s.common.tx,
            marker_xml,
            &s.cat,
            &s.val,
        );
        Ok(())
    })?;
    let mut out = Vec::new();
    t::radar_xml(&mut out, radar_style, &ser_xml);
    Ok(out)
}

pub(super) fn xy<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    use XlChartType as X;
    let scatter_style = if matches!(ct, X::XyScatterSmooth | X::XyScatterSmoothNoMarkers) {
        &b"smoothMarker"[..]
    } else {
        b"lineMarker"
    };
    let ser_xml = each_series(src, RewriteKind::Xy, |src, series, writer, xml| {
        let (idx, order, tx) = start(src, series, writer)?;
        let sp_pr_xml = if ct == X::XyScatter {
            t::XY_SP_PR_XML
        } else {
            b""
        };
        let marker_xml = if matches!(ct, X::XyScatterLinesNoMarkers | X::XyScatterSmoothNoMarkers) {
            t::XY_MARKER_XML
        } else {
            b""
        };
        let x_val = FragmentValue::read(src, writer, Fragment::XVal)?;
        let y_val = FragmentValue::read(src, writer, Fragment::YVal)?;
        let c = finish(src, idx, order, tx)?;
        t::xy_ser_xml(
            xml,
            &c.idx,
            &c.order,
            &c.tx,
            sp_pr_xml,
            marker_xml,
            &x_val.format(src)?,
            &y_val.format(src)?,
        );
        Ok(())
    })?;
    let mut out = Vec::new();
    t::xy_xml(&mut out, scatter_style, &ser_xml);
    Ok(out)
}

pub(super) fn bubble<S: ChartSource + ?Sized>(src: &mut S, ct: XlChartType) -> Result<Vec<u8>> {
    let ser_xml = each_series(src, RewriteKind::Bubble, |src, series, writer, xml| {
        let (idx, order, tx) = start(src, series, writer)?;
        let x_val = FragmentValue::read(src, writer, Fragment::XVal)?;
        let y_val = FragmentValue::read(src, writer, Fragment::YVal)?;
        let size = FragmentValue::read(src, writer, Fragment::BubbleSize)?;
        let bubble_3d = if ct == XlChartType::BubbleThreeDEffect {
            &b"1"[..]
        } else {
            b"0"
        };
        let c = finish(src, idx, order, tx)?;
        t::bubble_ser_xml(
            xml,
            &c.idx,
            &c.order,
            &c.tx,
            &x_val.format(src)?,
            &y_val.format(src)?,
            &size.format(src)?,
            bubble_3d,
        );
        Ok(())
    })?;
    let mut out = Vec::new();
    t::bubble_xml(&mut out, &ser_xml);
    Ok(out)
}

pub(super) fn write<S: ChartSource + ?Sized>(
    kind: super::WriterKind,
    chart_type_value: i64,
    src: &mut S,
) -> Result<Vec<u8>> {
    use super::WriterKind as W;
    let ct = chart_type(chart_type_value)?;
    match kind {
        W::Area => area(src, ct),
        W::Bar => bar(src, ct),
        W::Bubble => bubble(src, ct),
        W::Doughnut => doughnut(src, ct),
        W::Line => line(src, ct),
        W::Pie => pie(src, ct),
        W::Radar => radar(src, ct),
        W::Xy => xy(src, ct),
    }
}
