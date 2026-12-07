//! Plots (`c:*Chart` children of `c:plotArea`), as `pptx/chart/plot.py` reads and writes them.
//! The kind is decided by the tag, as upstream's `PlotFactory` (plot.py:230) does.

use super::Arg;
use super::oxml_chart::{x_chart_grouping_val, xpath_nodes};
use super::oxml_dispatch::{attr_bool, attr_int, attr_str};
use crate::enums::XlChartType;
use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::pyval::PyVal;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_bar_chart};
use crate::oxml::simpletypes::SimpleType;
use crate::py::PyInt;
use crate::xml::{Document, NodeId, QName};

const CHART_NS: &str = "http://schemas.openxmlformats.org/drawingml/2006/chart";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PlotKind {
    Area,
    Area3D,
    Bar,
    Bubble,
    Doughnut,
    Line,
    Pie,
    Radar,
    Xy,
    Unknown,
}

impl PlotKind {
    /// `PlotFactory`'s dictionary (plot.py:236-246); any other tag is `Unknown`, which upstream
    /// raises `ValueError("unsupported plot type ...")` for.
    pub fn from_tag(tag: &str) -> PlotKind {
        match tag {
            "c:areaChart" => PlotKind::Area,
            "c:area3DChart" => PlotKind::Area3D,
            "c:barChart" => PlotKind::Bar,
            "c:bubbleChart" => PlotKind::Bubble,
            "c:doughnutChart" => PlotKind::Doughnut,
            "c:lineChart" => PlotKind::Line,
            "c:pieChart" => PlotKind::Pie,
            "c:radarChart" => PlotKind::Radar,
            "c:scatterChart" => PlotKind::Xy,
            _ => PlotKind::Unknown,
        }
    }

    /// The kind of an xChart element, by its tag.
    pub fn of(doc: &Document, x_chart: NodeId) -> Result<PlotKind> {
        Ok(engine::nsptag(doc, x_chart)?.map_or(PlotKind::Unknown, |t| PlotKind::from_tag(&t)))
    }

    /// The entries of `PlotFactory`'s dictionary, in its order: each xChart's Clark name and kind.
    pub fn factory_entries() -> impl Iterator<Item = (String, PlotKind)> {
        [
            "areaChart",
            "area3DChart",
            "barChart",
            "bubbleChart",
            "doughnutChart",
            "lineChart",
            "pieChart",
            "radarChart",
            "scatterChart",
        ]
        .into_iter()
        .map(|local| {
            (
                format!("{{{CHART_NS}}}{local}"),
                PlotKind::from_tag(&format!("c:{local}")),
            )
        })
    }

    /// The kind of `x_chart`, or `PlotFactory`'s `ValueError` for a tag it has no class for.
    pub fn supported(doc: &Document, x_chart: NodeId) -> Result<PlotKind> {
        match PlotKind::of(doc, x_chart)? {
            PlotKind::Unknown => Err(Error::Value(
                UNSUPPORTED_PLOT.replace("%s", &doc.name(x_chart)?.clark()),
            )),
            kind => Ok(kind),
        }
    }

    /// The name of the plot class upstream builds for this kind.
    pub fn class_name(self) -> Option<&'static str> {
        Some(match self {
            PlotKind::Area => "AreaPlot",
            PlotKind::Area3D => "Area3DPlot",
            PlotKind::Bar => "BarPlot",
            PlotKind::Bubble => "BubblePlot",
            PlotKind::Doughnut => "DoughnutPlot",
            PlotKind::Line => "LinePlot",
            PlotKind::Pie => "PiePlot",
            PlotKind::Radar => "RadarPlot",
            PlotKind::Xy => "XyPlot",
            PlotKind::Unknown => return None,
        })
    }

    /// The kind `PlotTypeInspector.chart_type` dispatches a class name to (plot.py:265-275).
    pub fn from_class_name(name: &str) -> Option<PlotKind> {
        PlotKind::INSPECTED
            .into_iter()
            .find(|kind| kind.class_name() == Some(name))
    }

    /// The kinds with a class, in the order of `PlotTypeInspector.chart_type`'s table.
    pub const INSPECTED: [PlotKind; 9] = [
        PlotKind::Area,
        PlotKind::Area3D,
        PlotKind::Bar,
        PlotKind::Bubble,
        PlotKind::Doughnut,
        PlotKind::Line,
        PlotKind::Pie,
        PlotKind::Radar,
        PlotKind::Xy,
    ];

    /// The middle of the name of the `_differentiate_<..>_chart_type` method.
    pub fn method_stem(self) -> Option<&'static str> {
        Some(match self {
            PlotKind::Area => "area",
            PlotKind::Area3D => "area_3d",
            PlotKind::Bar => "bar",
            PlotKind::Bubble => "bubble",
            PlotKind::Doughnut => "doughnut",
            PlotKind::Line => "line",
            PlotKind::Pie => "pie",
            PlotKind::Radar => "radar",
            PlotKind::Xy => "xy",
            PlotKind::Unknown => return None,
        })
    }
}

/// What the `_differentiate_*` methods read from a plot's element, one method per upstream read.
pub trait PlotFacts {
    /// `element.xpath(expr)[0].get("val")`.
    type Style;
    /// `table[element.grouping_val]`.
    fn grouping(&mut self, table: &[(&'static str, XlChartType)]) -> Result<XlChartType>;
    /// `plot._element` read again, where upstream's line method reads it a second time.
    fn element_again(&mut self) -> Result<()> {
        Ok(())
    }
    /// `barChart.barDir.val == dir`.
    fn bar_dir_is(&mut self, dir: &'static str) -> Result<bool>;
    /// The `ValueError` for a `barDir` that is neither.
    fn bad_bar_dir(&mut self) -> Result<Error>;
    /// `bool(element.xpath(expr))`.
    fn any(&mut self, xpath: &'static str) -> Result<bool>;
    /// `found = element.xpath(expr)`; `found and found[0].get("val") == "none"`.
    fn first_is_none(&mut self, xpath: &'static str) -> Result<bool>;
    /// The truth of the first result's `.val`, `None` without a result.
    fn first_bool_val(&mut self, xpath: &'static str) -> Result<Option<bool>>;
    fn style(&mut self, xpath: &'static str) -> Result<Self::Style>;
    /// `style == value`, or `style is None`.
    fn style_is(&mut self, style: &Self::Style, value: Option<&'static str>) -> Result<bool>;
}

/// The decision tables of `PlotTypeInspector` (plot.py:283-412), written once.
pub fn chart_type<F: PlotFacts>(kind: PlotKind, facts: &mut F) -> Result<XlChartType> {
    use XlChartType as T;
    let grouped = |standard, stacked, percent| {
        [
            ("standard", standard),
            ("stacked", stacked),
            ("percentStacked", percent),
        ]
    };
    let clustered = |clustered, stacked, percent| {
        [
            ("clustered", clustered),
            ("stacked", stacked),
            ("percentStacked", percent),
        ]
    };
    Ok(match kind {
        PlotKind::Area3D => facts.grouping(&grouped(
            T::ThreeDArea,
            T::ThreeDAreaStacked,
            T::ThreeDAreaStacked100,
        ))?,
        PlotKind::Area => facts.grouping(&grouped(T::Area, T::AreaStacked, T::AreaStacked100))?,
        PlotKind::Bar => {
            if facts.bar_dir_is("bar")? {
                return facts.grouping(&clustered(
                    T::BarClustered,
                    T::BarStacked,
                    T::BarStacked100,
                ));
            }
            if facts.bar_dir_is("col")? {
                return facts.grouping(&clustered(
                    T::ColumnClustered,
                    T::ColumnStacked,
                    T::ColumnStacked100,
                ));
            }
            return Err(facts.bad_bar_dir()?);
        }
        PlotKind::Bubble => match facts.first_bool_val("c:ser/c:bubble3D")? {
            Some(true) => T::BubbleThreeDEffect,
            _ => T::Bubble,
        },
        PlotKind::Doughnut => {
            if facts.any("./c:ser/c:explosion")? {
                T::DoughnutExploded
            } else {
                T::Doughnut
            }
        }
        PlotKind::Line => {
            let hidden = facts.any("c:ser/c:marker/c:symbol[@val=\"none\"]")?;
            facts.element_again()?;
            facts.grouping(&if hidden {
                grouped(T::Line, T::LineStacked, T::LineStacked100)
            } else {
                grouped(
                    T::LineMarkers,
                    T::LineMarkersStacked,
                    T::LineMarkersStacked100,
                )
            })?
        }
        PlotKind::Pie => {
            if facts.any("./c:ser/c:explosion")? {
                T::PieExploded
            } else {
                T::Pie
            }
        }
        PlotKind::Radar => {
            let style = facts.style("c:radarStyle")?;
            if facts.style_is(&style, None)? {
                T::Radar
            } else if facts.style_is(&style, Some("filled"))? {
                T::RadarFilled
            } else if facts.first_is_none("c:ser/c:marker/c:symbol")? {
                T::Radar
            } else {
                T::RadarMarkers
            }
        }
        PlotKind::Xy => {
            let style = facts.style("c:scatterStyle")?;
            if facts.style_is(&style, Some("lineMarker"))? {
                if facts.any("c:ser/c:spPr/a:ln/a:noFill")? {
                    T::XyScatter
                } else if facts.first_is_none("c:ser/c:marker/c:symbol")? {
                    T::XyScatterLinesNoMarkers
                } else {
                    T::XyScatterLines
                }
            } else if facts.style_is(&style, Some("smoothMarker"))? {
                if facts.first_is_none("c:ser/c:marker/c:symbol")? {
                    T::XyScatterSmoothNoMarkers
                } else {
                    T::XyScatterSmooth
                }
            } else {
                T::XyScatter
            }
        }
        PlotKind::Unknown => {
            return Err(Error::NotImplemented(
                "chart_type() not implemented for an unknown plot".into(),
            ));
        }
    })
}

/// [`PlotFacts`] over an element of the document.
pub struct DocFacts<'a> {
    pub doc: &'a Document,
    pub x_chart: NodeId,
}

impl DocFacts<'_> {
    fn first(&self, xpath: &str) -> Result<Option<NodeId>> {
        Ok(xpath_nodes(self.doc, self.x_chart, xpath)?.first().copied())
    }

    fn bar_dir(&self) -> Result<String> {
        let bar_dir = ct_bar_chart::barDir(self.doc, self.x_chart)?;
        attr_str(self.doc, bar_dir, "val")
    }
}

impl PlotFacts for DocFacts<'_> {
    type Style = Option<String>;

    fn grouping(&mut self, table: &[(&'static str, XlChartType)]) -> Result<XlChartType> {
        let default = match PlotKind::of(self.doc, self.x_chart)? {
            PlotKind::Bar => "clustered",
            _ => "standard",
        };
        let grouping = x_chart_grouping_val(self.doc, self.x_chart, default)?;
        table
            .iter()
            .find(|(key, _)| *key == grouping)
            .map(|(_, kind)| *kind)
            .ok_or(Error::Key(grouping))
    }

    fn bar_dir_is(&mut self, dir: &'static str) -> Result<bool> {
        Ok(self.bar_dir()? == dir)
    }

    fn bad_bar_dir(&mut self) -> Result<Error> {
        Ok(Error::Value(BAD_BAR_DIR.replace("%s", &self.bar_dir()?)))
    }

    fn any(&mut self, xpath: &'static str) -> Result<bool> {
        Ok(self.first(xpath)?.is_some())
    }

    fn first_is_none(&mut self, xpath: &'static str) -> Result<bool> {
        match self.first(xpath)? {
            None => Ok(false),
            Some(found) => Ok(plain_attr(self.doc, found, "val")?.as_deref() == Some("none")),
        }
    }

    fn first_bool_val(&mut self, xpath: &'static str) -> Result<Option<bool>> {
        self.first(xpath)?
            .map(|found| attr_bool(self.doc, found, "val"))
            .transpose()
    }

    fn style(&mut self, xpath: &'static str) -> Result<Option<String>> {
        let Some(found) = self.first(xpath)? else {
            return Err(Error::Index("list index out of range".into()));
        };
        plain_attr(self.doc, found, "val")
    }

    fn style_is(&mut self, style: &Option<String>, value: Option<&'static str>) -> Result<bool> {
        Ok(style.as_deref() == value)
    }
}

/// `el.get(name)`.
fn plain_attr(doc: &Document, el: NodeId, name: &str) -> Result<Option<String>> {
    Ok(doc
        .attr(el, &QName::from_parts(None, name))?
        .map(str::to_owned))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Plot {
    pub node: NodeId,
    pub kind: PlotKind,
}

/// The attribute defaults upstream's optional-attribute setters compare with.
pub const GAP_WIDTH_DEFAULT: i128 = 150;
pub const OVERLAP_DEFAULT: i128 = 0;
pub const BUBBLE_SCALE_DEFAULT: i128 = 100;

/// `data_labels` of a plot without `c:dLbls` (plot.py:59).
pub const NO_DATA_LABELS: &str = "plot has no data labels, set has_data_labels = True first";
/// `PlotFactory`'s `ValueError` (plot.py:248), a `%` template over the tag.
pub const UNSUPPORTED_PLOT: &str = "unsupported plot type %s";
/// `PlotTypeInspector.chart_type`'s `NotImplementedError` (plot.py:278), over the class name.
pub const NOT_INSPECTED: &str = "chart_type() not implemented for %s";
/// The `ValueError` of a `barDir` that is neither direction (plot.py:314).
pub const BAD_BAR_DIR: &str = "invalid barChart.barDir value '%s'";

/// The templates of `validate_int` and `validate_int_in_range` (simpletypes.py:48-58). A caller
/// that holds the assigned object runs those comparisons itself and has CPython fill them.
pub const NOT_INTEGRAL: &str = "value must be an integral type, got %s";
pub const OUT_OF_RANGE: &str = "value must be in range %d to %d inclusive, got %d";

/// `el.set("val", text)`; `None` removes the attribute, as assigning an optional attribute its
/// default does.
pub fn write_val(doc: &mut Document, el: NodeId, text: Option<&str>) -> Result<()> {
    let name = QName::from_parts(None, "val");
    match text {
        Some(text) => doc.set_attr(el, name, text),
        None => doc.remove_attr(el, &name).map(drop),
    }
}

/// Which optional percentage of a plot a setter writes.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Percent {
    GapWidth,
    Overlap,
    BubbleScale,
}

impl Percent {
    pub fn default(self) -> i128 {
        match self {
            Percent::GapWidth => GAP_WIDTH_DEFAULT,
            Percent::Overlap => OVERLAP_DEFAULT,
            Percent::BubbleScale => BUBBLE_SCALE_DEFAULT,
        }
    }

    /// The child element that holds the percentage.
    pub fn child(self) -> &'static str {
        match self {
            Percent::GapWidth => "gapWidth",
            Percent::Overlap => "overlap",
            Percent::BubbleScale => "bubbleScale",
        }
    }

    /// The inclusive bounds of the attribute's simple type.
    pub fn range(self) -> (i128, i128) {
        match self {
            Percent::GapWidth => (0, 500),
            Percent::Overlap => (-100, 100),
            Percent::BubbleScale => (0, 300),
        }
    }

    /// Whether `el` is the element this percentage's child is, whose `val` has this simple type.
    pub fn holds(self, doc: &Document, el: NodeId) -> Result<bool> {
        Ok(
            engine::nsptag(doc, el)?
                .is_some_and(|tag| tag.strip_prefix("c:") == Some(self.child())),
        )
    }

    /// The type and range checks of the attribute's simple type, which upstream runs before it
    /// takes the text of the value.
    pub fn check(self, value: &Arg) -> Result<()> {
        let simple = match self {
            Percent::GapWidth => SimpleType::GapAmount,
            Percent::Overlap => SimpleType::Overlap,
            Percent::BubbleScale => SimpleType::BubbleScale,
        };
        simple.to_xml(value).map(drop)
    }
}

impl Plot {
    /// The plot over `el` when its tag is one a plot class is made for: any other element's
    /// members are upstream's attribute lookups on its own class.
    pub fn of_element(doc: &Document, el: NodeId) -> Result<Option<Plot>> {
        let kind = PlotKind::of(doc, el)?;
        Ok((kind != PlotKind::Unknown).then_some(Plot { node: el, kind }))
    }

    pub fn vary_by_categories(self, doc: &Document) -> Result<bool> {
        match engine::get_child(doc, self.node, BASEOXMLELEMENT, "varyColors")? {
            None => Ok(true),
            Some(vary) => attr_bool(doc, vary, "val"),
        }
    }

    pub fn set_vary_by_categories(self, doc: &mut Document, truthy: bool) -> Result<()> {
        let vary = engine::get_or_add(doc, self.node, BASEOXMLELEMENT, "get_or_add_varyColors")?;
        engine::set_attr(doc, vary, BASEOXMLELEMENT, "val", &PyVal::Bool(truthy))
    }

    pub fn has_data_labels(self, doc: &Document) -> Result<bool> {
        Ok(engine::get_child(doc, self.node, BASEOXMLELEMENT, "dLbls")?.is_some())
    }

    /// `has_data_labels = value`: false removes `c:dLbls`, true adds the default one when there
    /// is none.
    pub fn set_has_data_labels(self, doc: &mut Document, truthy: bool) -> Result<()> {
        if !truthy {
            return self.remove_data_labels(doc);
        }
        if !self.has_data_labels(doc)? {
            self.add_data_labels(doc)?;
        }
        Ok(())
    }

    pub fn remove_data_labels(self, doc: &mut Document) -> Result<()> {
        engine::remove(doc, self.node, BASEOXMLELEMENT, "_remove_dLbls")
    }

    /// `_add_dLbls()` and `showVal.val = True`.
    pub fn add_data_labels(self, doc: &mut Document) -> Result<()> {
        let labels = engine::add(doc, self.node, BASEOXMLELEMENT, "_add_dLbls", &[])?;
        let show_val = engine::node(engine::call_ref(doc, labels, BASEOXMLELEMENT, "showVal")?)?;
        engine::set_attr(doc, show_val, BASEOXMLELEMENT, "val", &PyVal::Bool(true))
    }

    pub fn data_labels(self, doc: &Document) -> Result<NodeId> {
        engine::get_child(doc, self.node, BASEOXMLELEMENT, "dLbls")?
            .ok_or_else(|| Error::Value(NO_DATA_LABELS.into()))
    }

    pub fn gap_width(self, doc: &Document) -> Result<PyInt> {
        self.percent(doc, Percent::GapWidth)
    }

    pub fn overlap(self, doc: &Document) -> Result<PyInt> {
        self.percent(doc, Percent::Overlap)
    }

    pub fn bubble_scale(self, doc: &Document) -> Result<PyInt> {
        self.percent(doc, Percent::BubbleScale)
    }

    pub fn percent(self, doc: &Document, which: Percent) -> Result<PyInt> {
        match engine::get_child(doc, self.node, BASEOXMLELEMENT, which.child())? {
            None => Ok(PyInt::Small(which.default())),
            Some(child) => attr_int(doc, child, "val"),
        }
    }

    /// The statements of `gap_width = value` that precede the check of the value.
    pub fn begin_gap_width(self, doc: &mut Document) -> Result<NodeId> {
        engine::get_or_add(doc, self.node, BASEOXMLELEMENT, "get_or_add_gapWidth")
    }

    pub fn remove_overlap(self, doc: &mut Document) -> Result<()> {
        engine::remove(doc, self.node, BASEOXMLELEMENT, "_remove_overlap")
    }

    pub fn begin_overlap(self, doc: &mut Document) -> Result<NodeId> {
        engine::get_or_add(doc, self.node, BASEOXMLELEMENT, "get_or_add_overlap")
    }

    /// `_remove_bubbleScale()` and, when `add`, `_add_bubbleScale()`.
    pub fn begin_bubble_scale(self, doc: &mut Document, add: bool) -> Result<Option<NodeId>> {
        engine::remove(doc, self.node, BASEOXMLELEMENT, "_remove_bubbleScale")?;
        if !add {
            return Ok(None);
        }
        engine::add(doc, self.node, BASEOXMLELEMENT, "_add_bubbleScale", &[]).map(Some)
    }

    /// `child.val = value`; a value equal to the attribute's default removes the attribute.
    pub fn finish_percent(doc: &mut Document, child: NodeId, value: &Arg) -> Result<()> {
        engine::set_attr(doc, child, BASEOXMLELEMENT, "val", value)
    }

    pub fn set_gap_width(self, doc: &mut Document, value: &Arg) -> Result<()> {
        let child = self.begin_gap_width(doc)?;
        Self::finish_percent(doc, child, value)
    }

    pub fn set_overlap(self, doc: &mut Document, value: &Arg) -> Result<()> {
        if value.py_eq(&PyVal::int(OVERLAP_DEFAULT)) {
            return self.remove_overlap(doc);
        }
        let child = self.begin_overlap(doc)?;
        Self::finish_percent(doc, child, value)
    }

    pub fn set_bubble_scale(self, doc: &mut Document, value: Option<&Arg>) -> Result<()> {
        let value = value.filter(|v| !matches!(v, PyVal::None));
        match (self.begin_bubble_scale(doc, value.is_some())?, value) {
            (Some(child), Some(value)) => Self::finish_percent(doc, child, value),
            _ => Ok(()),
        }
    }
}

#[cfg(test)]
mod tests;
