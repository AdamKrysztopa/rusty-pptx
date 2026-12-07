//! A plot's categories (`c:cat`), as `pptx/chart/category.py` reads them.

use std::cmp::Ordering;
use std::collections::BTreeMap;

use super::oxml_chart::{CatPts, py_cmp, x_chart_cat, x_chart_cat_pt_count, x_chart_cat_pts};
use super::oxml_dispatch::attr_int;
use super::oxml_series::ax_data_source_lvls;
use super::plot::Plot;
use crate::error::{Error, Result};
use crate::oxml::engine;
use crate::oxml::schema_generated::{BASEOXMLELEMENT, ct_lvl};
use crate::py::PyInt;
use crate::xml::{Document, NodeId};

/// The categories of an xChart.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Categories(pub NodeId);

/// What `Categories.flattened_labels` is made of.
#[derive(Debug)]
pub enum Flat {
    /// Flat categories, one tuple of one label per slot: the slot count and the labels of the
    /// points present, by slot. A slot without a point is labelled `""`.
    Leaves {
        count: usize,
        labels: BTreeMap<usize, Option<String>>,
        /// The first point whose label cannot be made; the labels end before it. Upstream raises
        /// it after the list of all `count` slots is made.
        error: Option<Error>,
    },
    /// Hierarchical categories (none at all without a `c:cat`), root first.
    Levels {
        rows: Vec<Vec<Option<String>>>,
        /// The most levels above the leaf level any row walked: upstream's recursion depth.
        levels_walked: usize,
    },
}

impl Categories {
    /// The categories of `el` when it is an xChart a plot class is made for.
    pub fn of_element(doc: &Document, el: NodeId) -> Result<Option<Categories>> {
        Ok(Plot::of_element(doc, el)?.map(|plot| Categories(plot.node)))
    }

    /// `c:ptCount/@val` of the first series that has one, 0 without.
    pub fn len(self, doc: &Document) -> Result<PyInt> {
        x_chart_cat_pt_count(doc, self.0)
    }

    /// `cat_pts` before the list is built.
    pub fn cat_pts(self, doc: &Document) -> Result<CatPts> {
        x_chart_cat_pts(doc, self.0)
    }

    /// `cat_pts[index]` with Python's list indexing; the list itself is not built.
    pub fn pt_at(self, doc: &Document, index: isize) -> Result<Option<NodeId>> {
        let pts = self.cat_pts(doc)?;
        let at = position(index, pts.len().ok_or(Error::Memory)?)?;
        Ok(pts.present.get(&at).copied())
    }

    pub fn depth(self, doc: &Document) -> Result<usize> {
        let Some(cat) = x_chart_cat(doc, self.0)? else {
            return Ok(0);
        };
        if engine::get_child(doc, cat, BASEOXMLELEMENT, "multiLvlStrRef")?.is_none() {
            return Ok(1);
        }
        Ok(ax_data_source_lvls(doc, cat)?.len())
    }

    /// The `c:lvl` elements, leaf level first; none without a `c:cat`.
    pub fn levels(self, doc: &Document) -> Result<Vec<NodeId>> {
        match x_chart_cat(doc, self.0)? {
            None => Ok(Vec::new()),
            Some(cat) => ax_data_source_lvls(doc, cat),
        }
    }

    /// The walk stops at the first leaf that would climb more than `max_walk` levels, where
    /// upstream's recursion has already raised: `levels_walked` is then past `max_walk` and the
    /// rows are incomplete.
    pub fn flattened_labels(self, doc: &Document, max_walk: usize) -> Result<Flat> {
        let mut rows = Vec::new();
        let mut levels_walked = 0;
        let nothing = Flat::Levels {
            rows: Vec::new(),
            levels_walked,
        };
        let Some(cat) = x_chart_cat(doc, self.0)? else {
            return Ok(nothing);
        };
        if engine::get_child(doc, cat, BASEOXMLELEMENT, "multiLvlStrRef")?.is_none() {
            return self.leaf_labels(doc);
        }
        let levels = ax_data_source_lvls(doc, cat)?;
        let Some((&leaf_level, above)) = levels.split_first() else {
            return Ok(nothing);
        };
        let leaves = ct_lvl::pt_lst(doc, leaf_level)?;
        // Each level's points, listed once; upstream lists them again for every leaf.
        let mut points: Vec<Vec<NodeId>> = Vec::new();
        for leaf in leaves {
            let mut labels = vec![label(doc, Some(leaf))?];
            let mut leaf_idx = None;
            for (depth, &level) in above.iter().enumerate() {
                if depth >= max_walk {
                    return Ok(Flat::Levels {
                        rows,
                        levels_walked: depth + 1,
                    });
                }
                if points.len() == depth {
                    points.push(ct_lvl::pt_lst(doc, level)?);
                }
                let parents = &points[depth];
                levels_walked = levels_walked.max(depth + 1);
                // `parent_level[0]`, whose label is made before any `idx` is compared.
                if let Some(&first) = parents.first() {
                    value_of(doc, first)?;
                }
                let found = parent_position(parents.len(), |at| {
                    value_of(doc, parents[at])?;
                    let idx = idx_of(doc, parents[at])?;
                    let leaf = match &leaf_idx {
                        Some(i) => i,
                        None => leaf_idx.insert(idx_of(doc, leaf)?),
                    };
                    Ok(py_cmp(&idx, leaf) == Ordering::Greater)
                })?;
                let Some(at) = found else {
                    break;
                };
                labels.push(label(doc, Some(parents[at]))?);
            }
            labels.reverse();
            rows.push(labels);
        }
        Ok(Flat::Levels {
            rows,
            levels_walked,
        })
    }

    fn leaf_labels(self, doc: &Document) -> Result<Flat> {
        let pts = x_chart_cat_pts(doc, self.0)?;
        let count = pts.len().ok_or(Error::Memory)?;
        let mut labels = BTreeMap::new();
        let mut error = None;
        for (at, pt) in pts.present {
            match label(doc, Some(pt)) {
                Ok(text) => {
                    labels.insert(at, text);
                }
                Err(e) => {
                    error = Some(e);
                    break;
                }
            }
        }
        Ok(Flat::Leaves {
            count,
            labels,
            error,
        })
    }
}

/// One level of a multi-level category hierarchy (`c:lvl`).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct CategoryLevel(pub NodeId);

impl CategoryLevel {
    /// The level over `el` when it is a `c:lvl`.
    pub fn of_element(doc: &Document, el: NodeId) -> Result<Option<CategoryLevel>> {
        Ok((engine::nsptag(doc, el)?.as_deref() == Some("c:lvl")).then_some(CategoryLevel(el)))
    }

    pub fn len(self, doc: &Document) -> Result<usize> {
        Ok(ct_lvl::pt_lst(doc, self.0)?.len())
    }

    /// `pt_lst[index]` with Python's list indexing; document order, whatever each `idx` says.
    pub fn pt_at(self, doc: &Document, index: isize) -> Result<NodeId> {
        let pts = ct_lvl::pt_lst(doc, self.0)?;
        Ok(pts[position(index, pts.len())?])
    }
}

/// `pt.v.text` as `Category.__new__` takes it: `""` without a `pt`, `None` for a `c:v` with no
/// text.
pub fn label(doc: &Document, pt: Option<NodeId>) -> Result<Option<String>> {
    let Some(pt) = pt else {
        return Ok(Some(String::new()));
    };
    Ok(doc.text(value_of(doc, pt)?)?.map(str::to_owned))
}

/// The position in a parent level of `parents` points of the parent of a leaf (category.py:135-139):
/// the first by default, else the last before the first whose `idx` exceeds the leaf's. `past_leaf`
/// is asked in document order and not after its first `true`. `None` for an empty level.
pub fn parent_position(
    parents: usize,
    mut past_leaf: impl FnMut(usize) -> Result<bool>,
) -> Result<Option<usize>> {
    let mut parent = 0;
    for at in 0..parents {
        if past_leaf(at)? {
            break;
        }
        parent = at;
    }
    Ok((parents > 0).then_some(parent))
}

/// Python's index into a list of `len` items.
fn position(index: isize, len: usize) -> Result<usize> {
    let at = if index < 0 {
        len.checked_sub(index.unsigned_abs())
    } else {
        Some(index.unsigned_abs()).filter(|&i| i < len)
    };
    at.ok_or_else(|| Error::Index("list index out of range".into()))
}

/// `pt.v`, which making a `Category` of `pt` requires.
fn value_of(doc: &Document, pt: NodeId) -> Result<NodeId> {
    engine::get_required(doc, pt, BASEOXMLELEMENT, "v")
}

fn idx_of(doc: &Document, pt: NodeId) -> Result<PyInt> {
    attr_int(doc, pt, "idx")
}

#[cfg(test)]
mod tests;
