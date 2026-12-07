//! Chart workbooks: the `.xlsx` blob python-pptx 1.0.2 embeds for a chart, reproduced
//! as XlsxWriter 3.3.1 writes it (`pptx/chart/xlsx.py` `CategoryWorkbookWriter`,
//! `XyWorkbookWriter`, `BubbleWorkbookWriter`), plus the worksheet references those
//! writers hand to the chart XML.
//!
//! [`Workbook`] is the one-sheet XlsxWriter workbook python-pptx drives: `add_format`
//! with a number format, `set_column` and `write`/`write_column` with XlsxWriter's type
//! dispatch, including strings that become formulas, array formulas, dynamic-array
//! formulas or hyperlinks. Every XML member of [`Workbook::into_xlsx`] is byte-identical
//! to XlsxWriter's; only `docProps/core.xml` carries a fixed timestamp instead of the
//! wall clock.

mod formula;
mod num;
mod parts;
mod url;
mod zip;

pub use zip::FileSizeError;

use std::collections::{BTreeMap, HashMap};

use crate::error::{Error, Result};
pub use formula::CharClass;
use url::{Url, UrlKind, utf16_len};

/// Timestamp written to `docProps/core.xml` (XlsxWriter writes the current UTC time).
pub const DEFAULT_CREATED: &str = "1980-01-01T00:00:00Z";

pub const TIMEZONE_ERROR: &str = "Excel doesn't support timezones in datetimes. Set the tzinfo \
in the datetime/time object to None or use the 'remove_timezone' Workbook() option";

const NAN_INF_ERROR: &str =
    "NAN/INF not supported in write_number() without 'nan_inf_to_errors' Workbook() option";

const ROW_MAX: usize = 1_048_576;
const COL_MAX: usize = 16_384;
const STR_MAX: usize = 32_767;
const MAX_URL_LENGTH: usize = 2079;
const MAX_URLS: u32 = 65_530;
const MAX_DIGIT_WIDTH: u32 = 7;
const CELL_PADDING: u32 = 5;

/// A parsed `xlsxwriter.url.Url` passed directly to `Worksheet.write()`.
#[derive(Debug)]
pub struct UrlData {
    pub internal: bool,
    pub external: bool,
    pub link: String,
    pub relationship_link: String,
    pub text: String,
    pub anchor: String,
    pub tip: String,
}

/// A value handed to `Worksheet.write()`, already classified the way XlsxWriter's
/// `_write` dispatch classifies Python objects.
#[derive(Debug)]
pub enum Value {
    /// `None`.
    Blank,
    Bool(bool),
    /// `int`, `float`, `Fraction` or anything `float()` accepts.
    Number(f64),
    /// A finite `decimal.Decimal` as `as_tuple()` gives it, written with Decimal's own
    /// `format(v, ".16G")`. NaN and infinities are `Number` values.
    Decimal {
        negative: bool,
        digits: String,
        exponent: i64,
    },
    Str(String),
    /// An `xlsxwriter.url.Url` object.
    Url(UrlData),
    Date {
        year: i32,
        month: u32,
        day: u32,
    },
    DateTime {
        year: i32,
        month: u32,
        day: u32,
        hour: u32,
        minute: u32,
        second: u32,
        microsecond: u32,
    },
    Time {
        hour: u32,
        minute: u32,
        second: u32,
        microsecond: u32,
    },
    /// Normalised as Python's `timedelta` stores it.
    TimeDelta {
        days: i64,
        seconds: i64,
        microseconds: i64,
    },
    /// A value whose conversion failed; `write` returns this error when it reaches it,
    /// so the error surfaces in the same order as upstream.
    Fail(Error),
    /// A date or time whose conversion fails (a timezone-aware value): like `Fail`,
    /// but raised only for a cell inside the sheet, as `_write_datetime` checks the
    /// cell position first.
    DateTimeFail(Error),
}

/// The `num_format` of an `add_format({"num_format": ...})` call.
#[derive(Debug)]
pub enum NumFormat {
    Text(String),
    /// A non-`str` value: `key` is its `str()`, `index` the decimal text of its `int()`, which
    /// Python does not bound.
    Index {
        key: String,
        index: String,
    },
    /// A non-`str` value whose `int()` raised; the error surfaces when the workbook is
    /// closed, and only if a cell uses the format.
    Invalid {
        key: String,
        error: Error,
    },
}

impl NumFormat {
    pub fn text(s: impl Into<String>) -> NumFormat {
        NumFormat::Text(s.into())
    }

    fn key(&self) -> &str {
        match self {
            NumFormat::Text(s) => s,
            NumFormat::Index { key, .. } | NumFormat::Invalid { key, .. } => key,
        }
    }
}

impl Default for NumFormat {
    fn default() -> Self {
        NumFormat::Text("General".to_owned())
    }
}

/// A format created by [`Workbook::add_format`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct FormatId(usize);

const URL_FORMAT: FormatId = FormatId(0);

#[derive(Debug)]
enum CellData {
    Number(f64),
    NumberText(String),
    String(u32),
    Formula(String),
    ArrayFormula { formula: String, dynamic: bool },
    Blank,
    Boolean(bool),
}

#[derive(Debug)]
struct Cell {
    row: u32,
    col: u32,
    format: Option<FormatId>,
    data: CellData,
}

#[derive(Debug, Default)]
struct SharedStrings {
    index: HashMap<String, u32>,
    strings: Vec<String>,
    count: u32,
}

impl SharedStrings {
    fn get_index(&mut self, s: String) -> u32 {
        self.count += 1;
        if let Some(&i) = self.index.get(&s) {
            return i;
        }
        let i = self.strings.len() as u32;
        self.strings.push(s.clone());
        self.index.insert(s, i);
        i
    }
}

#[derive(Debug, Clone, Copy)]
struct Dims {
    row_min: u32,
    row_max: u32,
    col_min: u32,
    col_max: u32,
}

/// One-worksheet workbook as python-pptx builds it with XlsxWriter.
#[derive(Debug)]
pub struct Workbook {
    date_1904: bool,
    created: String,
    /// Index 0 is XlsxWriter's default URL format; user formats follow.
    formats: Vec<Option<NumFormat>>,
    cells: Vec<Cell>,
    hyperlinks: HashMap<(u32, u32), Url>,
    col_widths: BTreeMap<u32, u32>,
    dims: Option<Dims>,
    sst: SharedStrings,
    hlink_count: u32,
    has_dynamic_arrays: bool,
    char_class: CharClass,
}

impl Default for Workbook {
    fn default() -> Self {
        Workbook::new()
    }
}

fn to_i64(n: usize) -> i64 {
    i64::try_from(n).unwrap_or(i64::MAX)
}

fn truncate_utf16(s: &mut String, max: usize) -> bool {
    if s.len() <= max || utf16_len(s) <= max {
        return false;
    }
    let mut units = 0;
    for (at, c) in s.char_indices() {
        units += c.len_utf16();
        if units > max {
            s.truncate(at);
            break;
        }
    }
    true
}

impl Workbook {
    pub fn new() -> Workbook {
        Workbook {
            date_1904: false,
            created: DEFAULT_CREATED.to_owned(),
            formats: vec![None],
            cells: Vec::new(),
            hyperlinks: HashMap::new(),
            col_widths: BTreeMap::new(),
            dims: None,
            sst: SharedStrings::default(),
            hlink_count: 0,
            has_dynamic_arrays: false,
            char_class: CharClass {
                alnum: crate::py::isalnum,
                alpha: crate::py::isalpha,
            },
        }
    }

    /// Legacy compatibility: warnings are returned by `write_at_with_warning` instead.
    pub fn take_warnings(&mut self) -> Vec<String> {
        Vec::new()
    }

    /// Replace the character predicates that decide formula and path dispatch.
    pub fn set_char_class(&mut self, class: CharClass) {
        self.char_class = class;
    }

    /// W3CDTF text for `dcterms:created` and `dcterms:modified`.
    pub fn set_created(&mut self, created: impl Into<String>) {
        self.created = created.into();
    }

    pub fn add_format(&mut self, num_format: NumFormat) -> FormatId {
        self.formats.push(Some(num_format));
        FormatId(self.formats.len() - 1)
    }

    /// `set_column(first, last, width)` with a width in characters and no format.
    pub fn set_column(&mut self, first_col: usize, last_col: usize, width: f64) -> i32 {
        let (first, last) = if first_col > last_col {
            (last_col, first_col)
        } else {
            (first_col, last_col)
        };
        if last >= COL_MAX {
            return -1;
        }
        let pixels = if width == 0.0 {
            0
        } else if width < 1.0 {
            (width * f64::from(MAX_DIGIT_WIDTH + CELL_PADDING) + 0.5) as u32
        } else {
            (width * f64::from(MAX_DIGIT_WIDTH) + 0.5) as u32 + CELL_PADDING
        };
        for col in first..=last {
            self.col_widths.insert(col as u32, pixels);
        }
        0
    }

    fn check_dimensions(&mut self, row: i64, col: i64) -> Option<(u32, u32)> {
        if row < 0 || col < 0 || row >= ROW_MAX as i64 || col >= COL_MAX as i64 {
            return None;
        }
        let (r, c) = (row as u32, col as u32);
        self.dims = Some(match self.dims {
            None => Dims {
                row_min: r,
                row_max: r,
                col_min: c,
                col_max: c,
            },
            Some(d) => Dims {
                row_min: d.row_min.min(r),
                row_max: d.row_max.max(r),
                col_min: d.col_min.min(c),
                col_max: d.col_max.max(c),
            },
        });
        Some((r, c))
    }

    fn store(&mut self, row: u32, col: u32, format: Option<FormatId>, data: CellData) {
        self.cells.push(Cell {
            row,
            col,
            format,
            data,
        });
    }

    /// `Worksheet.write(row, col, value, cell_format)`; returns XlsxWriter's status code.
    pub fn write(
        &mut self,
        row: usize,
        col: usize,
        value: Value,
        format: Option<FormatId>,
    ) -> Result<i32> {
        self.write_at(to_i64(row), to_i64(col), value, format)
    }

    /// `write` with a signed position; a cell outside the sheet gives -1 as in XlsxWriter.
    pub fn write_at(
        &mut self,
        row: i64,
        col: i64,
        value: Value,
        format: Option<FormatId>,
    ) -> Result<i32> {
        self.write_at_with_warning(row, col, value, format)
            .map(|(status, _)| status)
    }

    /// Write a cell and return its warning, if any, with the status of that write.
    pub fn write_at_with_warning(
        &mut self,
        row: i64,
        col: i64,
        value: Value,
        format: Option<FormatId>,
    ) -> Result<(i32, Option<String>)> {
        let mut warning = None;
        let status = self.write_at_inner(row, col, value, format, &mut warning)?;
        Ok((status, warning))
    }

    fn write_at_inner(
        &mut self,
        row: i64,
        col: i64,
        value: Value,
        format: Option<FormatId>,
        warning: &mut Option<String>,
    ) -> Result<i32> {
        match value {
            Value::Blank => Ok(self.write_blank(row, col, format)),
            Value::Bool(b) => {
                let Some((r, c)) = self.check_dimensions(row, col) else {
                    return Ok(-1);
                };
                self.store(r, c, format, CellData::Boolean(b));
                Ok(0)
            }
            Value::Number(n) => self.write_number(row, col, n, format),
            Value::Decimal {
                negative,
                digits,
                exponent,
            } => {
                if num::decimal_overflows(&digits, exponent) {
                    return Err(Error::Type(NAN_INF_ERROR.to_owned()));
                }
                let Some((r, c)) = self.check_dimensions(row, col) else {
                    return Ok(-1);
                };
                let text = num::decimal_g16(negative, &digits, exponent);
                self.store(r, c, format, CellData::NumberText(text));
                Ok(0)
            }
            Value::Str(s) => self.write_token_as_string(row, col, s, format, warning),
            Value::Url(u) => self.write_url_data(row, col, u, format, warning),
            Value::Date { year, month, day } => {
                num::check_date(year, month, day)?;
                let days = num::ordinal(year, month, day) - num::epoch_ordinal(self.date_1904);
                let t = num::excel_serial(num::DateKind::Date, days, 0, 0, false, self.date_1904);
                Ok(self.write_datetime(row, col, t, format))
            }
            Value::DateTime {
                year,
                month,
                day,
                hour,
                minute,
                second,
                microsecond,
            } => {
                num::check_date(year, month, day)?;
                num::check_time(hour, minute, second, microsecond)?;
                let days = num::ordinal(year, month, day) - num::epoch_ordinal(self.date_1904);
                let seconds = i64::from(hour * 3600 + minute * 60 + second);
                let t = num::excel_serial(
                    num::DateKind::DateTime,
                    days,
                    seconds,
                    i64::from(microsecond),
                    (year, month, day) == (1900, 1, 1),
                    self.date_1904,
                );
                Ok(self.write_datetime(row, col, t, format))
            }
            Value::Time {
                hour,
                minute,
                second,
                microsecond,
            } => {
                num::check_time(hour, minute, second, microsecond)?;
                let seconds = i64::from(hour * 3600 + minute * 60 + second);
                let t = num::excel_serial(
                    num::DateKind::Time,
                    0,
                    seconds,
                    i64::from(microsecond),
                    false,
                    self.date_1904,
                );
                Ok(self.write_datetime(row, col, t, format))
            }
            Value::TimeDelta {
                days,
                seconds,
                microseconds,
            } => {
                let t = num::excel_serial(
                    num::DateKind::TimeDelta,
                    days,
                    seconds,
                    microseconds,
                    false,
                    self.date_1904,
                );
                Ok(self.write_datetime(row, col, t, format))
            }
            Value::Fail(e) => Err(e),
            Value::DateTimeFail(e) => match self.check_dimensions(row, col) {
                None => Ok(-1),
                Some(_) => Err(e),
            },
        }
    }

    /// `Worksheet.write_column`: stops at the first non-zero status and returns it.
    pub fn write_column(
        &mut self,
        row: usize,
        col: usize,
        values: impl IntoIterator<Item = Value>,
        format: Option<FormatId>,
    ) -> Result<i32> {
        for (i, value) in values.into_iter().enumerate() {
            let code = self.write(row.saturating_add(i), col, value, format)?;
            if code != 0 {
                return Ok(code);
            }
        }
        Ok(0)
    }

    fn write_blank(&mut self, row: i64, col: i64, format: Option<FormatId>) -> i32 {
        if format.is_none() {
            return 0;
        }
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return -1;
        };
        self.store(r, c, format, CellData::Blank);
        0
    }

    fn write_number(
        &mut self,
        row: i64,
        col: i64,
        n: f64,
        format: Option<FormatId>,
    ) -> Result<i32> {
        if !n.is_finite() {
            return Err(Error::Type(NAN_INF_ERROR.to_owned()));
        }
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return Ok(-1);
        };
        self.store(r, c, format, CellData::Number(n));
        Ok(0)
    }

    fn write_datetime(&mut self, row: i64, col: i64, t: f64, format: Option<FormatId>) -> i32 {
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return -1;
        };
        self.store(r, c, format, CellData::Number(t));
        0
    }

    fn write_string(&mut self, row: i64, col: i64, mut s: String, format: Option<FormatId>) -> i32 {
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return -1;
        };
        let code = if truncate_utf16(&mut s, STR_MAX) {
            -2
        } else {
            0
        };
        let index = self.sst.get_index(s);
        self.store(r, c, format, CellData::String(index));
        code
    }

    fn write_token_as_string(
        &mut self,
        row: i64,
        col: i64,
        token: String,
        format: Option<FormatId>,
        warning: &mut Option<String>,
    ) -> Result<i32> {
        if token.is_empty() {
            return Ok(self.write_blank(row, col, format));
        }
        if token.starts_with('=') || (token.starts_with("{=") && token.ends_with('}')) {
            return Ok(self.write_formula(row, col, &token, format));
        }
        if url::looks_like_url(&token) {
            return self.write_url(row, col, &token, format, warning);
        }
        Ok(self.write_string(row, col, token, format))
    }

    fn write_formula(&mut self, row: i64, col: i64, f: &str, format: Option<FormatId>) -> i32 {
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return -1;
        };
        let dynamic = formula::is_dynamic(f, &self.char_class);
        let data = if dynamic || (f.starts_with('{') && f.ends_with('}')) {
            if dynamic {
                self.has_dynamic_arrays = true;
            }
            CellData::ArrayFormula {
                formula: formula::prepare(f, &self.char_class),
                dynamic,
            }
        } else {
            CellData::Formula(formula::prepare(f, &self.char_class))
        };
        self.store(r, c, format, data);
        0
    }

    fn write_url(
        &mut self,
        row: i64,
        col: i64,
        token: &str,
        format: Option<FormatId>,
        warning: &mut Option<String>,
    ) -> Result<i32> {
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return Ok(-1);
        };
        let (url_str, anchor_str) = token.split_once('#').unwrap_or((token, ""));
        if utf16_len(url_str) > MAX_URL_LENGTH || utf16_len(anchor_str) > MAX_URL_LENGTH {
            *warning = Some(format!(
                "Ignoring URL '{token}' with link or location/anchor > {MAX_URL_LENGTH} characters since it exceeds Excel's limit for URLs."
            ));
            return Ok(-3);
        }
        let url = Url::parse(token, &self.char_class)?;
        self.hlink_count += 1;
        if self.hlink_count > MAX_URLS {
            *warning = Some(format!(
                "Ignoring URL '{token}' since it exceeds Excel's limit of 65,530 URLs per worksheet."
            ));
            return Ok(-4);
        }
        let format = Some(format.unwrap_or(URL_FORMAT));
        self.write_string(row, col, url.text.clone(), format);
        self.hyperlinks.insert((r, c), url);
        Ok(0)
    }

    fn write_url_data(
        &mut self,
        row: i64,
        col: i64,
        u: UrlData,
        format: Option<FormatId>,
        warning: &mut Option<String>,
    ) -> Result<i32> {
        let Some((r, c)) = self.check_dimensions(row, col) else {
            return Ok(-1);
        };
        // Url objects have already been validated before their components were escaped.
        self.hlink_count += 1;
        if self.hlink_count > MAX_URLS {
            *warning = Some(format!(
                "Ignoring URL '{}' since it exceeds Excel's limit of 65,530 URLs per worksheet.",
                u.link
            ));
            return Ok(-4);
        }
        let kind = if u.internal {
            UrlKind::Internal
        } else if u.external {
            UrlKind::External
        } else {
            UrlKind::Url
        };
        let url = Url {
            kind,
            link: u.link,
            relationship_link: u.relationship_link,
            text: u.text,
            anchor: u.anchor,
            tip: u.tip,
        };
        let format = Some(format.unwrap_or(URL_FORMAT));
        self.write_string(row, col, url.text.clone(), format);
        self.hyperlinks.insert((r, c), url);
        Ok(0)
    }

    /// Replaces the stored numeric text of an existing cell at `(row, col)` during close-time
    /// Python formatting.
    pub fn set_number_text(&mut self, row: u32, col: u32, text: String) {
        if let Some(cell) = self
            .cells
            .iter_mut()
            .rev()
            .find(|c| c.row == row && c.col == col)
        {
            cell.data = CellData::NumberText(text);
        }
    }

    /// The slot most recently appended by a successful numeric write.
    pub fn last_cell_slot(&self) -> Option<usize> {
        self.cells.len().checked_sub(1)
    }

    /// Replace the numeric text at a previously retained cell slot.
    pub fn set_number_text_at_slot(&mut self, slot: usize, text: String) {
        if let Some(cell) = self.cells.get_mut(slot) {
            cell.data = CellData::NumberText(text);
        }
    }

    /// Closes the workbook: the `.xlsx` bytes XlsxWriter's `Workbook.close()` writes.
    pub fn into_xlsx(self) -> Result<Vec<u8>> {
        parts::package(self)
    }
}

/// Category labels of one hierarchy level: `(leaf offset, label)` as `Categories.levels`
/// yields them.
pub type CategoryLevel = Vec<(usize, Value)>;

#[derive(Debug, Default)]
pub struct CategoriesInput {
    /// `Categories.depth`; 0 without categories, when `levels` still holds one empty level.
    pub depth: usize,
    pub number_format: NumFormat,
    /// `Categories.levels`, leaf level first.
    pub levels: Vec<CategoryLevel>,
}

#[derive(Debug)]
pub struct CategorySeriesInput {
    pub name: Value,
    pub number_format: NumFormat,
    pub values: Vec<Value>,
}

#[derive(Debug, Default)]
pub struct CategoryChartInput {
    pub categories: CategoriesInput,
    pub series: Vec<CategorySeriesInput>,
}

#[derive(Debug)]
pub struct XySeriesInput {
    pub name: Value,
    pub number_format: NumFormat,
    pub x_values: Vec<Value>,
    pub y_values: Vec<Value>,
    /// Bubble charts only.
    pub bubble_sizes: Vec<Value>,
}

#[derive(Debug, Default)]
pub struct XyChartInput {
    pub number_format: NumFormat,
    pub series: Vec<XySeriesInput>,
}

/// `CategoryWorkbookWriter._populate_worksheet`.
pub fn category_workbook(input: CategoryChartInput) -> Result<Workbook> {
    let mut wb = Workbook::new();
    let CategoryChartInput { categories, series } = input;
    let depth = categories.depth;
    let cat_format = wb.add_format(categories.number_format);
    for (idx, level) in categories.levels.into_iter().enumerate() {
        let col = depth as i128 - idx as i128 - 1;
        if !(0..COL_MAX as i128).contains(&col) {
            continue;
        }
        let col = col as i64;
        wb.set_column(col as usize, col as usize, 10.0);
        for (off, name) in level {
            if off < ROW_MAX - 1 {
                wb.write_at(off as i64 + 1, col, name, Some(cat_format))?;
            }
        }
    }
    for (idx, s) in series.into_iter().enumerate() {
        let format = wb.add_format(s.number_format);
        let col = idx.saturating_add(depth);
        wb.write(0, col, s.name, None)?;
        wb.write_column(1, col, s.values, Some(format))?;
    }
    Ok(wb)
}

fn xy_like(input: XyChartInput, bubble: bool) -> Result<Workbook> {
    let mut wb = Workbook::new();
    let chart_format = wb.add_format(input.number_format);
    let mut data_point_offset = 0_usize;
    for (index, s) in input.series.into_iter().enumerate() {
        let series_format = wb.add_format(s.number_format);
        let offset = index.saturating_mul(2).saturating_add(data_point_offset);
        data_point_offset = data_point_offset.saturating_add(s.x_values.len());
        wb.write_column(offset.saturating_add(1), 0, s.x_values, Some(chart_format))?;
        wb.write(offset, 1, s.name, None)?;
        wb.write_column(offset.saturating_add(1), 1, s.y_values, Some(series_format))?;
        if bubble {
            wb.write(offset, 2, Value::Str("Size".to_owned()), None)?;
            wb.write_column(
                offset.saturating_add(1),
                2,
                s.bubble_sizes,
                Some(chart_format),
            )?;
        }
    }
    Ok(wb)
}

/// `XyWorkbookWriter._populate_worksheet`; a series' length is its X-value count.
pub fn xy_workbook(input: XyChartInput) -> Result<Workbook> {
    xy_like(input, false)
}

/// `BubbleWorkbookWriter._populate_worksheet`.
pub fn bubble_workbook(input: XyChartInput) -> Result<Workbook> {
    xy_like(input, true)
}

/// `CategoryWorkbookWriter._column_reference`: 1-based column number to letters.
pub fn column_reference(column_number: i64) -> Result<String> {
    if !(1..=16384).contains(&column_number) {
        return Err(Error::Value(
            "column_number must be in range 1-16384".to_owned(),
        ));
    }
    let mut name = String::with_capacity(3);
    push_col_name(&mut name, column_number as u32 - 1);
    Ok(name)
}

pub(crate) fn push_col_name(out: &mut String, col: u32) {
    let mut n = col + 1;
    let mut buf = [0u8; 7];
    let mut at = buf.len();
    while n > 0 {
        let rem = match n % 26 {
            0 => 26,
            r => r,
        };
        at -= 1;
        buf[at] = b'A' + (rem - 1) as u8;
        n = (n - 1) / 26;
    }
    out.push_str(std::str::from_utf8(&buf[at..]).expect("ascii letters"));
}

/// `CategoryWorkbookWriter.categories_ref`, including its `chr()` column letter for
/// hierarchies deeper than 26 levels.
pub fn categories_ref(depth: usize, leaf_count: usize) -> Result<String> {
    if depth == 0 {
        return Err(Error::Value("chart data contains no categories".to_owned()));
    }
    let code = depth
        .checked_add(64)
        .and_then(|c| u32::try_from(c).ok())
        .and_then(char::from_u32)
        .ok_or_else(|| Error::Value("chr() arg not in range(0x110000)".to_owned()))?;
    Ok(format!("Sheet1!$A$2:${code}${}", leaf_count as u128 + 1))
}

/// Worksheet layout a chart's series live in.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Layout {
    Category { depth: usize, leaf_count: usize },
    Xy,
    Bubble,
}

/// Position of one series in its chart data.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct SeriesPos {
    /// `series.index`.
    pub index: usize,
    /// `len(series)`.
    pub len: usize,
    /// `series.data_point_offset` (XY and bubble layouts).
    pub data_point_offset: usize,
}

/// The worksheet references upstream's workbook writers give the chart XML for a series.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SeriesRanges {
    /// `series_name_ref`.
    pub name_ref: String,
    /// `categories_ref` (category layout with categories) or `x_values_ref`.
    pub categories_ref: Option<String>,
    /// `values_ref` or `y_values_ref`.
    pub values_ref: String,
    /// `bubble_sizes_ref`.
    pub bubble_sizes_ref: Option<String>,
}

pub fn series_ranges(layout: Layout, series: SeriesPos) -> Result<SeriesRanges> {
    match layout {
        Layout::Category { depth, leaf_count } => {
            let column = 1 + depth as u128 + series.index as u128;
            let col = column_reference(i64::try_from(column).unwrap_or(i64::MAX))?;
            Ok(SeriesRanges {
                name_ref: format!("Sheet1!${col}$1"),
                categories_ref: if depth == 0 {
                    None
                } else {
                    Some(categories_ref(depth, leaf_count)?)
                },
                values_ref: format!("Sheet1!${col}$2:${col}${}", series.len as u128 + 1),
                bubble_sizes_ref: None,
            })
        }
        Layout::Xy | Layout::Bubble => {
            let offset = series.index as u128 * 2 + series.data_point_offset as u128;
            let top = offset + 2;
            let bottom = top + series.len as u128 - 1;
            let column = |c: char| format!("Sheet1!${c}${top}:${c}${bottom}");
            Ok(SeriesRanges {
                name_ref: format!("Sheet1!$B${}", offset + 1),
                categories_ref: Some(column('A')),
                values_ref: column('B'),
                bubble_sizes_ref: (layout == Layout::Bubble).then(|| column('C')),
            })
        }
    }
}

#[cfg(test)]
mod tests;
