//! Chart data as the writers read it (`pptx/chart/data.py` objects, `pptx/chart/xmlwriter.py` reads).
//!
//! The core never owns a data model: upstream's chart data is Python's (instances, user subclasses,
//! mocks), so the writers pull what they need through [`ChartSource`], one call per read upstream
//! makes, in upstream's order. An object the source hands out is an [`Obj`]: an opaque handle the
//! source keeps alive until the call ends, or until the loop pass that asked for it releases it.
//! A source may run user code and fail at any call; the writers return that error at once and
//! leave nothing half-written.
//!
//! Text is bytes ("generalised UTF-8": UTF-8 that may hold lone surrogates). The writers never
//! validate it; `escape` is bytewise.

use crate::error::{Error, Result};

use super::rewriter::{Fragment, RewriteKind};
pub use super::xmlwriter::sites_generated::Attr;

pub const DEFAULT_NUMBER_FORMAT: &str = "General";

pub type Text = Vec<u8>;

/// A value the source holds: chart data, a series, a category, a number, a string, an iterator.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub struct Obj(pub u32);

/// One series in a chart writer, rendered natively or by a caller's writer object.
#[derive(Clone, Copy)]
pub enum SeriesWriter {
    Native(Obj),
    Custom,
}

/// What `xml.sax.saxutils.escape` is applied to.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Escape {
    /// `escape(x)`.
    Plain,
    /// `escape(str(x))`.
    Str,
}

pub trait ChartSource {
    /// The chart data itself (`self._chart_data`).
    fn root(&self) -> Obj;

    /// `owner.<attr>`; the attribute and its owner kind are `attr`'s.
    fn attr(&mut self, owner: Obj, attr: Attr) -> Result<Obj>;

    /// `seq[0]`.
    fn item0(&mut self, seq: Obj) -> Result<Obj>;

    /// `iter(obj)`: `for ... in obj`, `enumerate(obj)`.
    fn iter(&mut self, obj: Obj) -> Result<Obj>;

    /// `next(it)`; `None` when it is exhausted.
    fn next(&mut self, it: Obj) -> Result<Option<Obj>>;

    /// `len(obj)`.
    fn len(&mut self, obj: Obj) -> Result<usize>;

    /// `if obj:`.
    fn truth(&mut self, obj: Obj) -> Result<bool>;

    /// `obj == n`.
    fn eq_int(&mut self, obj: Obj, n: i64) -> Result<bool>;

    /// Resolve a pie or doughnut explosion flag at the point each series needs it.
    fn exploded(&mut self, default: bool) -> Result<bool> {
        Ok(default)
    }

    /// Resolve the concrete writer at construction. Pie supplies no series so the class lookup
    /// can precede evaluation of the `chart_data[0]` argument.
    fn series_writer(&mut self, _kind: RewriteKind, series: Option<Obj>) -> Result<SeriesWriter> {
        let data = match series {
            Some(data) => data,
            None => self.item0(self.root())?,
        };
        Ok(SeriesWriter::Native(data))
    }

    /// Enter or leave the chart writer's `_ser_xml` frame, which owns its current writer.
    fn series_xml_frame(&mut self, enter: bool) {
        self.frames(if enter { 1 } else { -1 });
    }

    /// Leave the frame, passing its error through for sources that own a writer.
    fn leave_series_xml(&mut self, _error: Option<&mut Error>) {
        self.series_xml_frame(false);
    }

    /// Read a custom writer's fragment property. Its result is formatted with the other fields
    /// after all properties have been read.
    fn custom_series_fragment(&mut self, fragment: Fragment) -> Result<Obj> {
        Err(Error::Attribute(fragment.xml_property().into()))
    }

    /// `obj is None`.
    fn is_none(&mut self, obj: Obj) -> Result<bool>;

    /// `format(obj, "")`, which is what `"{x}".format(x=obj)` does.
    fn format(&mut self, obj: Obj) -> Result<Text>;

    /// `escape(obj)` or `escape(str(obj))`: the object it returns, which the template's field
    /// formats later, as any other value.
    fn escape(&mut self, obj: Obj, how: Escape) -> Result<Obj>;

    /// `category.numeric_str_val(date_1904)`.
    fn numeric_str_val(&mut self, category: Obj, date_1904: bool) -> Result<Obj>;

    /// The writer enters (`delta > 0`) or leaves (`< 0`) that many Python functions upstream has
    /// at this point and the Rust code does not (`_ser_xml`, `val_xml`, `pt_xml`, ..). A source
    /// that runs user code adds them to the recursion depth it reports. Never an error.
    fn frames(&mut self, delta: isize) {
        let _ = delta;
    }

    /// A point among the handles handed out so far.
    fn mark(&mut self) -> usize {
        0
    }

    /// Lets go of every handle handed out since `mark`. A loop calls it after each pass:
    /// upstream's loop variable holds one item at a time.
    fn release(&mut self, mark: usize) {
        let _ = mark;
    }

    /// `for idx, name in level:` then `(idx, escape("%s" % name)) -> '%d' % idx, '%s' % escaped`:
    /// the pair's two texts, in the order the statement produces them.
    fn level_pt(&mut self, pair: Obj) -> Result<(Text, Text)>;
}

/// `xml.sax.saxutils.escape`: `&`, `<` and `>` only.
pub fn escape(data: &[u8]) -> Text {
    let mut out = Vec::with_capacity(data.len());
    for &b in data {
        match b {
            b'&' => out.extend_from_slice(b"&amp;"),
            b'<' => out.extend_from_slice(b"&lt;"),
            b'>' => out.extend_from_slice(b"&gt;"),
            _ => out.push(b),
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart::xmlwriter::sites_generated::SITES;

    #[test]
    fn the_default_number_format_is_general() {
        assert_eq!(DEFAULT_NUMBER_FORMAT, "General");
    }

    // saxutils.escape: `&` first, then `<` and `>`; quotes are untouched.
    #[test]
    fn escape_is_saxutils_escape() {
        assert_eq!(
            escape(br#"A&B <x> "q" ]]>"#),
            br#"A&amp;B &lt;x&gt; "q" ]]&gt;"#
        );
        assert_eq!(escape(b"&amp;"), b"&amp;amp;");
    }

    // The sites table is the specification of the trait: each data read it lists is one `Attr`,
    // and each `Attr` is read at some site.
    #[test]
    fn every_site_maps_to_one_method() {
        let ops: std::collections::BTreeSet<&str> = SITES.iter().map(|s| s.op).collect();
        let known = [
            "read",
            "iter",
            "getitem",
            "len",
            "truth",
            "eq_int",
            "is_none",
            "format",
            "format_d",
            "percent_d",
            "percent_s",
        ];
        for op in &ops {
            assert!(known.contains(op), "site operator {op} has no trait method");
        }
        let reads: std::collections::BTreeSet<&str> = SITES
            .iter()
            .filter(|s| s.op == "read")
            .map(|s| s.expr)
            .collect();
        let attrs: std::collections::BTreeSet<&str> = Attr::ALL.iter().map(|a| a.expr()).collect();
        assert_eq!(reads, attrs);
        assert_eq!(Attr::ALL.len(), attrs.len());
    }
}
