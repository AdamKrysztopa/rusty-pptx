//! The three series writers (`_CategorySeriesXmlWriter`, `_XySeriesXmlWriter`,
//! `_BubbleSeriesXmlWriter`, xmlwriter.py:101-205, 1364-1775).
//!
//! Each fragment exists in two flavours upstream: `*_xml` as text for the chart writers, and the
//! same template with ` xmlns:c=..` in its first tag for the rewriter, which parses it. One
//! function serves both; `Flavor` is the `nsdecls` slot.

use super::templates_generated as t;
use crate::chart::data::{Attr, ChartSource, Escape, Obj, Text};
use crate::error::Result;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Flavor {
    Text,
    Parse,
}

impl Flavor {
    fn nsdecls(self) -> &'static [u8] {
        match self {
            Flavor::Text => b"",
            Flavor::Parse => t::NSDECLS_C_ATTR,
        }
    }
}

/// `f` inside `n` more Python functions of upstream's than the Rust has (`ChartSource::frames`).
pub(super) fn framed<S: ChartSource + ?Sized, T>(
    src: &mut S,
    n: isize,
    f: impl FnOnce(&mut S) -> Result<T>,
) -> Result<T> {
    src.frames(n);
    let r = f(src);
    src.frames(-n);
    r
}

/// `for item in it`, letting go after each pass of what the pass read.
pub(crate) fn for_each<S: ChartSource + ?Sized>(
    src: &mut S,
    it: Obj,
    mut pass: impl FnMut(&mut S, Obj) -> Result<()>,
) -> Result<()> {
    loop {
        let held = src.mark();
        let Some(item) = src.next(it)? else {
            return Ok(());
        };
        pass(src, item)?;
        src.release(held);
    }
}

fn int(n: usize) -> Text {
    n.to_string().into_bytes()
}

/// `self.name`: `escape(self._series.name)`.
pub fn name<S: ChartSource + ?Sized>(src: &mut S, series: Obj) -> Result<Obj> {
    framed(src, 1, |src| {
        let n = src.attr(series, Attr::SeriesName)?;
        src.escape(n, Escape::Plain)
    })
}

/// `tx_xml` / `tx`.
pub fn tx<S: ChartSource + ?Sized>(src: &mut S, series: Obj, flavor: Flavor) -> Result<Text> {
    framed(src, 1, |src| {
        let wksht_ref = src.attr(series, Attr::SeriesNameRef)?;
        let series_name = name(src, series)?;
        let wksht_ref = src.format(wksht_ref)?;
        let series_name = src.format(series_name)?;
        let mut out = Vec::new();
        t::base_series_tx_tmpl(&mut out, flavor.nsdecls(), &wksht_ref, &series_name);
        Ok(out)
    })
}

/// `pt_xml(values)`: the `c:ptCount` and the `c:pt` of every value that is not `None`.
pub fn pt_xml<S: ChartSource + ?Sized>(src: &mut S, values: Obj) -> Result<Text> {
    framed(src, 1, |src| {
        let mut out = Vec::new();
        t::base_series_pt_xml_0(&mut out, &int(src.len(values)?));
        let it = src.iter(values)?;
        let mut idx = 0usize;
        for_each(src, it, |src, value| {
            if !src.is_none(value)? {
                let value = src.format(value)?;
                t::base_series_pt_xml_1(&mut out, &int(idx), &value);
            }
            idx += 1;
            Ok(())
        })?;
        Ok(out)
    })
}

/// `numRef_xml(wksht_ref, number_format, values)`.
pub fn num_ref_xml<S: ChartSource + ?Sized>(
    src: &mut S,
    wksht_ref: Obj,
    number_format: Obj,
    values: Obj,
) -> Result<Text> {
    framed(src, 1, |src| {
        let pt_xml = pt_xml(src, values)?;
        let wksht_ref = src.format(wksht_ref)?;
        let number_format = src.format(number_format)?;
        let mut out = Vec::new();
        t::base_series_num_ref_xml(&mut out, &wksht_ref, &number_format, &pt_xml);
        Ok(out)
    })
}

/// `_cat_num_pt_xml`.
pub fn cat_num_pt_xml<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    date_1904: bool,
) -> Result<Text> {
    framed(src, 1, |src| {
        let categories = src.attr(series, Attr::SeriesCategories)?;
        let it = src.iter(categories)?;
        let mut out = Vec::new();
        let mut idx = 0usize;
        for_each(src, it, |src, category| {
            let label = src.numeric_str_val(category, date_1904)?;
            let label = src.format(label)?;
            t::cat_series_cat_num_pt_xml(&mut out, &int(idx), &label);
            idx += 1;
            Ok(())
        })?;
        Ok(out)
    })
}

/// `_cat_pt_xml`.
pub fn cat_pt_xml<S: ChartSource + ?Sized>(src: &mut S, series: Obj) -> Result<Text> {
    framed(src, 1, |src| {
        let categories = src.attr(series, Attr::SeriesCategories)?;
        let it = src.iter(categories)?;
        let mut out = Vec::new();
        let mut idx = 0usize;
        for_each(src, it, |src, category| {
            let label = src.attr(category, Attr::CategoryLabel)?;
            let label = src.escape(label, Escape::Str)?;
            let label = src.format(label)?;
            t::cat_series_cat_pt_xml(&mut out, &int(idx), &label);
            idx += 1;
            Ok(())
        })?;
        Ok(out)
    })
}

/// `_lvl_xml(categories)`.
pub fn lvl_xml<S: ChartSource + ?Sized>(src: &mut S, categories: Obj) -> Result<Text> {
    framed(src, 1, |src| {
        let levels = src.attr(categories, Attr::CategoriesLevels)?;
        let it = src.iter(levels)?;
        let mut out = Vec::new();
        for_each(src, it, |src, level| {
            let mut pts = Vec::new();
            let pairs = src.iter(level)?;
            for_each(src, pairs, |src, pair| {
                let (idx, name) = src.level_pt(pair)?;
                t::cat_series_lvl_xml_0(&mut pts, &idx, &name);
                Ok(())
            })?;
            t::cat_series_lvl_xml_1(&mut out, &pts);
            Ok(())
        })?;
        Ok(out)
    })
}

/// `cat_xml` / `cat`.
pub fn cat<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    date_1904: bool,
    flavor: Flavor,
) -> Result<Text> {
    framed(src, 1, |src| {
        let categories = src.attr(series, Attr::SeriesCategories)?;
        let mut out = Vec::new();
        let are_numeric = src.attr(categories, Attr::CategoriesAreNumeric)?;
        if src.truth(are_numeric)? {
            let wksht_ref = src.attr(series, Attr::SeriesCategoriesRef)?;
            let number_format = src.attr(categories, Attr::CategoriesNumberFormat)?;
            let cat_count = src.attr(categories, Attr::CategoriesLeafCount)?;
            let pts = cat_num_pt_xml(src, series, date_1904)?;
            let wksht_ref = src.format(wksht_ref)?;
            let number_format = src.format(number_format)?;
            let cat_count = src.format(cat_count)?;
            t::cat_series_num_ref_cat_tmpl(
                &mut out,
                flavor.nsdecls(),
                &wksht_ref,
                &number_format,
                &cat_count,
                &pts,
            );
            return Ok(out);
        }
        let depth = src.attr(categories, Attr::CategoriesDepth)?;
        if src.eq_int(depth, 1)? {
            let wksht_ref = src.attr(series, Attr::SeriesCategoriesRef)?;
            let cat_count = src.attr(categories, Attr::CategoriesLeafCount)?;
            let pts = cat_pt_xml(src, series)?;
            let wksht_ref = src.format(wksht_ref)?;
            let cat_count = src.format(cat_count)?;
            t::cat_series_cat_tmpl(&mut out, flavor.nsdecls(), &wksht_ref, &cat_count, &pts);
            return Ok(out);
        }
        let wksht_ref = src.attr(series, Attr::SeriesCategoriesRef)?;
        let cat_count = src.attr(categories, Attr::CategoriesLeafCount)?;
        let lvl = lvl_xml(src, categories)?;
        let wksht_ref = src.format(wksht_ref)?;
        let cat_count = src.format(cat_count)?;
        t::cat_series_multi_lvl_cat_tmpl(&mut out, flavor.nsdecls(), &wksht_ref, &cat_count, &lvl);
        Ok(out)
    })
}

/// `_val_pt_xml`.
pub fn val_pt_xml<S: ChartSource + ?Sized>(src: &mut S, series: Obj) -> Result<Text> {
    framed(src, 1, |src| {
        let values = src.attr(series, Attr::SeriesValues)?;
        let it = src.iter(values)?;
        let mut out = Vec::new();
        let mut idx = 0usize;
        for_each(src, it, |src, value| {
            if !src.is_none(value)? {
                let value = src.format(value)?;
                t::cat_series_val_pt_xml(&mut out, &int(idx), &value);
            }
            idx += 1;
            Ok(())
        })?;
        Ok(out)
    })
}

/// `val_xml` / `val`.
pub fn val<S: ChartSource + ?Sized>(src: &mut S, series: Obj, flavor: Flavor) -> Result<Text> {
    framed(src, 1, |src| {
        let values_ref = src.attr(series, Attr::SeriesValuesRef)?;
        let number_format = src.attr(series, Attr::SeriesNumberFormat)?;
        let val_count = src.len(series)?;
        let pts = val_pt_xml(src, series)?;
        let values_ref = src.format(values_ref)?;
        let number_format = src.format(number_format)?;
        let mut out = Vec::new();
        t::cat_series_val_tmpl(
            &mut out,
            flavor.nsdecls(),
            &values_ref,
            &number_format,
            &int(val_count),
            &pts,
        );
        Ok(out)
    })
}

/// `numRef_xml(self._series.<ref>, self._series.number_format, self._series.<values>)`.
fn series_num_ref<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    ref_attr: Attr,
    values_attr: Attr,
) -> Result<Text> {
    let wksht_ref = src.attr(series, ref_attr)?;
    let number_format = src.attr(series, Attr::SeriesNumberFormat)?;
    let values = src.attr(series, values_attr)?;
    num_ref_xml(src, wksht_ref, number_format, values)
}

/// `xVal_xml` / `xVal`.
pub fn x_val<S: ChartSource + ?Sized>(src: &mut S, series: Obj, flavor: Flavor) -> Result<Text> {
    framed(src, 1, |src| {
        let num_ref = series_num_ref(src, series, Attr::SeriesXValuesRef, Attr::SeriesXValues)?;
        let mut out = Vec::new();
        t::xy_series_x_val_tmpl(&mut out, flavor.nsdecls(), &num_ref);
        Ok(out)
    })
}

/// `yVal_xml` / `yVal`.
pub fn y_val<S: ChartSource + ?Sized>(src: &mut S, series: Obj, flavor: Flavor) -> Result<Text> {
    framed(src, 1, |src| {
        let num_ref = series_num_ref(src, series, Attr::SeriesYValuesRef, Attr::SeriesYValues)?;
        let mut out = Vec::new();
        t::xy_series_y_val_tmpl(&mut out, flavor.nsdecls(), &num_ref);
        Ok(out)
    })
}

/// `bubbleSize_xml` / `bubbleSize`.
pub fn bubble_size<S: ChartSource + ?Sized>(
    src: &mut S,
    series: Obj,
    flavor: Flavor,
) -> Result<Text> {
    framed(src, 1, |src| {
        let num_ref = series_num_ref(
            src,
            series,
            Attr::SeriesBubbleSizesRef,
            Attr::SeriesBubbleSizes,
        )?;
        let mut out = Vec::new();
        t::bubble_series_bubble_size_tmpl(&mut out, flavor.nsdecls(), &num_ref);
        Ok(out)
    })
}

/// A template property of a series writer.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Template {
    Tx,
    Cat,
    NumRefCat,
    MultiLvlCat,
    Val,
    XVal,
    YVal,
    BubbleSize,
}

/// The text of the template property, each slot written `{name}` as `str.format` reads it: the
/// generated function of the template, given the slot names as the slot values.
pub fn template(which: Template) -> Text {
    let mut out = Vec::new();
    match which {
        Template::Tx => {
            t::base_series_tx_tmpl(&mut out, b"{nsdecls}", b"{wksht_ref}", b"{series_name}")
        }
        Template::Cat => t::cat_series_cat_tmpl(
            &mut out,
            b"{nsdecls}",
            b"{wksht_ref}",
            b"{cat_count}",
            b"{cat_pt_xml}",
        ),
        Template::NumRefCat => t::cat_series_num_ref_cat_tmpl(
            &mut out,
            b"{nsdecls}",
            b"{wksht_ref}",
            b"{number_format}",
            b"{cat_count}",
            b"{cat_pt_xml}",
        ),
        Template::MultiLvlCat => t::cat_series_multi_lvl_cat_tmpl(
            &mut out,
            b"{nsdecls}",
            b"{wksht_ref}",
            b"{cat_count}",
            b"{lvl_xml}",
        ),
        Template::Val => t::cat_series_val_tmpl(
            &mut out,
            b"{nsdecls}",
            b"{values_ref}",
            b"{number_format}",
            b"{val_count}",
            b"{val_pt_xml}",
        ),
        Template::XVal => t::xy_series_x_val_tmpl(&mut out, b"{nsdecls}", b"{numRef_xml}"),
        Template::YVal => t::xy_series_y_val_tmpl(&mut out, b"{nsdecls}", b"{numRef_xml}"),
        Template::BubbleSize => {
            t::bubble_series_bubble_size_tmpl(&mut out, b"{nsdecls}", b"{numRef_xml}");
        }
    }
    out
}
