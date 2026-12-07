//! `pptx.oxml.simpletypes` and `BaseXmlEnum.from_xml/to_xml`: attribute text to Python
//! values and back, with upstream's validation order and messages.

use super::pyval::{
    CENTIPOINTS, EnumMember, Num, PyVal, XmlEnum, float_to_int, int_text, percent_d, percent1,
    py_fmod, round_to_int,
};
use crate::error::{Error, Result};
use crate::py::{
    PyInt, decimal_value, float_error, int_error, parse_float, parse_int, py_float_str,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SimpleType {
    XsdAnyUri,
    XsdBoolean,
    XsdDouble,
    XsdId,
    XsdInt,
    XsdLong,
    XsdString,
    XsdToken,
    XsdUnsignedByte,
    XsdUnsignedInt,
    XsdUnsignedShort,
    Angle,
    AxisUnit,
    BarDir,
    BubbleScale,
    ContentType,
    Coordinate,
    Coordinate32,
    Coordinate32Unqualified,
    CoordinateUnqualified,
    Direction,
    DrawingElementId,
    Extension,
    GapAmount,
    Grouping,
    HexColorRGB,
    LayoutMode,
    LblOffset,
    LineWidth,
    MarkerSize,
    Orientation,
    Overlap,
    Percentage,
    PlaceholderSize,
    PositiveCoordinate,
    PositiveFixedAngle,
    PositiveFixedPercentage,
    RelationshipId,
    SlideId,
    SlideSizeCoordinate,
    Style,
    TargetMode,
    TextFontScalePercentOrPercentString,
    TextFontSize,
    TextIndentLevelType,
    TextSpacingPercentOrPercentString,
    TextSpacingPoint,
    TextTypeface,
    TextWrappingType,
    UniversalMeasure,
    Enum(&'static XmlEnum),
}

use SimpleType as S;

const DEGREE_INCREMENTS: i128 = 60000;
const THREE_SIXTY: i128 = 360 * DEGREE_INCREMENTS;

fn type_err(msg: &str, v: &PyVal) -> Error {
    Error::Type(format!("{msg}, got {}", v.type_repr()))
}

fn validate_float(v: &PyVal) -> Result<Num> {
    v.number()
        .ok_or_else(|| type_err("value must be a number", v))
}

fn validate_int(v: &PyVal) -> Result<PyInt> {
    v.integral()
        .ok_or_else(|| type_err("value must be an integral type", v))
}

fn validate_string(v: &PyVal) -> Result<&str> {
    match v {
        PyVal::Str(s) => Ok(s),
        _ => Err(type_err("value must be a string", v)),
    }
}

fn validate_float_in_range(v: &PyVal, min: f64, max: f64) -> Result<()> {
    let n = validate_float(v)?.as_f64();
    if n < min || n > max {
        return Err(Error::Value(format!(
            "value must be in range {} to {} inclusive, got {}",
            py_float_str(min),
            py_float_str(max),
            v.str()?
        )));
    }
    Ok(())
}

fn validate_int_in_range(v: &PyVal, min: i128, max: i128) -> Result<()> {
    let n = validate_int(v)?.saturated();
    if n < min || n > max {
        return Err(Error::Value(format!(
            "value must be in range {min} to {max} inclusive, got {}",
            percent_d(v)?
        )));
    }
    Ok(())
}

fn validate_members(v: &PyVal, members: &[&str]) -> Result<()> {
    let s = validate_string(v)?;
    if !members.contains(&s) {
        let tuple = format!(
            "({})",
            members
                .iter()
                .map(|m| format!("'{m}'"))
                .collect::<Vec<_>>()
                .join(", ")
        );
        return Err(Error::Value(format!("must be one of {tuple}, got '{s}'")));
    }
    Ok(())
}

fn int_of(s: &str) -> Result<PyInt> {
    parse_int(s).ok_or_else(|| Error::Value(int_error(s)))
}

fn int_to_float(i: &PyInt) -> Result<f64> {
    i.to_f64()
        .ok_or_else(|| Error::Overflow("int too large to convert to float".into()))
}

fn float_of(s: &str) -> Result<f64> {
    parse_float(s).ok_or_else(|| Error::Value(float_error(s)))
}

/// `s[:-k]` and `s[-k:]` by code points.
fn split_tail(s: &str, k: usize) -> (&str, &str) {
    let n = s.chars().count();
    let cut = s
        .char_indices()
        .nth(n.saturating_sub(k))
        .map_or(s.len(), |(i, _)| i);
    (&s[..cut], &s[cut..])
}

/// Whether `int(s, 16)` accepts `s`: blanks, a sign, an optional `0x`/`0X` that may be followed
/// by one underscore, then hex digits with single underscores between them.
fn is_hex_int(s: &str) -> bool {
    let t = s.trim_matches(crate::py::is_num_space);
    let mut body = t.strip_prefix(['+', '-']).unwrap_or(t);
    if let Some(rest) = body.strip_prefix("0x").or_else(|| body.strip_prefix("0X")) {
        body = rest.strip_prefix('_').unwrap_or(rest);
    }
    let chars: Vec<char> = body.chars().collect();
    if chars.is_empty() {
        return false;
    }
    let hex = |c: char| c.is_ascii_hexdigit() || decimal_value(c).is_some();
    for (i, &c) in chars.iter().enumerate() {
        if c == '_' {
            if i == 0 || i + 1 == chars.len() || !hex(chars[i - 1]) || !hex(chars[i + 1]) {
                return false;
            }
        } else if !hex(c) {
            return false;
        }
    }
    true
}

fn universal_measure(s: &str) -> Result<PyVal> {
    let (float_part, units) = split_tail(s, 2);
    let quantity = float_of(float_part)?;
    let multiplier = match units {
        "mm" => 36000.0,
        "cm" => 360000.0,
        "in" => 914400.0,
        "pt" => 12700.0,
        "pc" | "pi" => 152400.0,
        other => return Err(Error::Key(other.to_owned())),
    };
    Ok(PyVal::emu(round_to_int(quantity * multiplier)?))
}

fn has_measure_units(s: &str) -> bool {
    s.contains('i') || s.contains('m') || s.contains('p')
}

fn percent_literal_int(s: &str) -> Result<PyVal> {
    Ok(PyVal::Int(int_of(&s.replace('%', ""))?))
}

/// `int(round(value * 60000)) % 21600000`: for an int Python's arithmetic is exact, and
/// `(v * 60000) % (360 * 60000)` is `60000 * (v % 360)`.
fn angle_units_mod(n: &Num) -> Result<i128> {
    match n {
        Num::Int(i) => Ok(i.rem_euclid(360) * DEGREE_INCREMENTS),
        Num::Float(f) => Ok(round_to_int(f * DEGREE_INCREMENTS as f64)?.rem_euclid(THREE_SIXTY)),
    }
}

impl SimpleType {
    /// The upstream class (or enumeration) name.
    pub fn name(&self) -> &'static str {
        match self {
            S::XsdAnyUri => "XsdAnyUri",
            S::XsdBoolean => "XsdBoolean",
            S::XsdDouble => "XsdDouble",
            S::XsdId => "XsdId",
            S::XsdInt => "XsdInt",
            S::XsdLong => "XsdLong",
            S::XsdString => "XsdString",
            S::XsdToken => "XsdToken",
            S::XsdUnsignedByte => "XsdUnsignedByte",
            S::XsdUnsignedInt => "XsdUnsignedInt",
            S::XsdUnsignedShort => "XsdUnsignedShort",
            S::Angle => "ST_Angle",
            S::AxisUnit => "ST_AxisUnit",
            S::BarDir => "ST_BarDir",
            S::BubbleScale => "ST_BubbleScale",
            S::ContentType => "ST_ContentType",
            S::Coordinate => "ST_Coordinate",
            S::Coordinate32 => "ST_Coordinate32",
            S::Coordinate32Unqualified => "ST_Coordinate32Unqualified",
            S::CoordinateUnqualified => "ST_CoordinateUnqualified",
            S::Direction => "ST_Direction",
            S::DrawingElementId => "ST_DrawingElementId",
            S::Extension => "ST_Extension",
            S::GapAmount => "ST_GapAmount",
            S::Grouping => "ST_Grouping",
            S::HexColorRGB => "ST_HexColorRGB",
            S::LayoutMode => "ST_LayoutMode",
            S::LblOffset => "ST_LblOffset",
            S::LineWidth => "ST_LineWidth",
            S::MarkerSize => "ST_MarkerSize",
            S::Orientation => "ST_Orientation",
            S::Overlap => "ST_Overlap",
            S::Percentage => "ST_Percentage",
            S::PlaceholderSize => "ST_PlaceholderSize",
            S::PositiveCoordinate => "ST_PositiveCoordinate",
            S::PositiveFixedAngle => "ST_PositiveFixedAngle",
            S::PositiveFixedPercentage => "ST_PositiveFixedPercentage",
            S::RelationshipId => "ST_RelationshipId",
            S::SlideId => "ST_SlideId",
            S::SlideSizeCoordinate => "ST_SlideSizeCoordinate",
            S::Style => "ST_Style",
            S::TargetMode => "ST_TargetMode",
            S::TextFontScalePercentOrPercentString => "ST_TextFontScalePercentOrPercentString",
            S::TextFontSize => "ST_TextFontSize",
            S::TextIndentLevelType => "ST_TextIndentLevelType",
            S::TextSpacingPercentOrPercentString => "ST_TextSpacingPercentOrPercentString",
            S::TextSpacingPoint => "ST_TextSpacingPoint",
            S::TextTypeface => "ST_TextTypeface",
            S::TextWrappingType => "ST_TextWrappingType",
            S::UniversalMeasure => "ST_UniversalMeasure",
            S::Enum(e) => e.name,
        }
    }

    /// Every simple type except enumerations, for lookups by upstream name.
    pub const ALL: &'static [SimpleType] = &[
        S::XsdAnyUri,
        S::XsdBoolean,
        S::XsdDouble,
        S::XsdId,
        S::XsdInt,
        S::XsdLong,
        S::XsdString,
        S::XsdToken,
        S::XsdUnsignedByte,
        S::XsdUnsignedInt,
        S::XsdUnsignedShort,
        S::Angle,
        S::AxisUnit,
        S::BarDir,
        S::BubbleScale,
        S::ContentType,
        S::Coordinate,
        S::Coordinate32,
        S::Coordinate32Unqualified,
        S::CoordinateUnqualified,
        S::Direction,
        S::DrawingElementId,
        S::Extension,
        S::GapAmount,
        S::Grouping,
        S::HexColorRGB,
        S::LayoutMode,
        S::LblOffset,
        S::LineWidth,
        S::MarkerSize,
        S::Orientation,
        S::Overlap,
        S::Percentage,
        S::PlaceholderSize,
        S::PositiveCoordinate,
        S::PositiveFixedAngle,
        S::PositiveFixedPercentage,
        S::RelationshipId,
        S::SlideId,
        S::SlideSizeCoordinate,
        S::Style,
        S::TargetMode,
        S::TextFontScalePercentOrPercentString,
        S::TextFontSize,
        S::TextIndentLevelType,
        S::TextSpacingPercentOrPercentString,
        S::TextSpacingPoint,
        S::TextTypeface,
        S::TextWrappingType,
        S::UniversalMeasure,
    ];

    pub fn by_name(name: &str) -> Option<SimpleType> {
        Self::ALL.iter().copied().find(|t| t.name() == name)
    }

    /// `from_xml(xml_value)`.
    pub fn from_xml(&self, s: &str) -> Result<PyVal> {
        Ok(match self {
            S::XsdBoolean => {
                if !matches!(s, "1" | "0" | "true" | "false") {
                    return Err(Error::InvalidXml(format!(
                        "value must be one of '1', '0', 'true' or 'false', got '{s}'"
                    )));
                }
                PyVal::Bool(matches!(s, "1" | "true"))
            }
            S::XsdDouble | S::AxisUnit => PyVal::Float(float_of(s)?),
            S::XsdInt
            | S::XsdLong
            | S::XsdUnsignedByte
            | S::XsdUnsignedInt
            | S::XsdUnsignedShort
            | S::CoordinateUnqualified
            | S::DrawingElementId
            | S::MarkerSize
            | S::SlideId
            | S::Style
            | S::TextFontSize
            | S::TextIndentLevelType => PyVal::Int(int_of(s)?),
            S::Angle | S::PositiveFixedAngle => {
                let rot = int_of(s)?.rem_euclid(THREE_SIXTY);
                PyVal::Float(rot as f64 / DEGREE_INCREMENTS as f64)
            }
            S::BubbleScale | S::GapAmount | S::Overlap => {
                if s.contains('%') {
                    percent_literal_int(s)?
                } else {
                    PyVal::Int(int_of(s)?)
                }
            }
            S::LblOffset => {
                if s.ends_with('%') {
                    percent_literal_int(s)?
                } else {
                    PyVal::Int(int_of(s)?)
                }
            }
            S::Coordinate | S::Coordinate32 => {
                if has_measure_units(s) {
                    universal_measure(s)?
                } else {
                    PyVal::emu(int_of(s)?)
                }
            }
            S::Coordinate32Unqualified
            | S::LineWidth
            | S::PositiveCoordinate
            | S::SlideSizeCoordinate => PyVal::emu(int_of(s)?),
            S::Percentage | S::PositiveFixedPercentage => {
                if s.contains('%') {
                    PyVal::Float(float_of(split_tail(s, 1).0)? / 100.0)
                } else {
                    PyVal::Float(int_to_float(&int_of(s)?)? / 100000.0)
                }
            }
            S::TextFontScalePercentOrPercentString => {
                if s.ends_with('%') {
                    PyVal::Float(float_of(split_tail(s, 1).0)?)
                } else {
                    PyVal::Float(int_to_float(&int_of(s)?)? / 1000.0)
                }
            }
            S::TextSpacingPercentOrPercentString => {
                if s.ends_with('%') {
                    PyVal::Float(float_of(split_tail(s, 1).0)? / 100.0)
                } else {
                    PyVal::Float(int_to_float(&int_of(s)?)? / 100000.0)
                }
            }
            S::TextSpacingPoint => PyVal::Length {
                class: CENTIPOINTS,
                emu: int_of(s)?.mul_small(127),
            },
            S::UniversalMeasure => universal_measure(s)?,
            S::Enum(e) => {
                let m = (!s.is_empty())
                    .then(|| e.members.iter().find(|m| m.xml == Some(s)))
                    .flatten();
                match m {
                    Some(member) => PyVal::Enum { cls: e, member },
                    None => {
                        return Err(Error::Value(format!(
                            "{} has no XML mapping for {}",
                            e.name,
                            crate::py::repr_str(s)
                        )));
                    }
                }
            }
            _ => PyVal::Str(s.to_owned()),
        })
    }

    fn validate(&self, v: &PyVal) -> Result<()> {
        match self {
            S::XsdBoolean => {
                if !(v.py_eq(&PyVal::Bool(true)) || v.py_eq(&PyVal::Bool(false))) {
                    return Err(Error::Type(percent1(
                        "only True or False (and possibly None) may be assigned, got '%s'",
                        v,
                    )?));
                }
            }
            S::XsdDouble | S::Angle | S::PositiveFixedAngle => {
                validate_float(v)?;
            }
            S::AxisUnit => {
                if validate_float(v)?.as_f64() <= 0.0 {
                    return Err(Error::Value(percent1(
                        "must be positive numeric value, got %s",
                        v,
                    )?));
                }
            }
            S::XsdInt | S::Coordinate32 | S::Coordinate32Unqualified => {
                validate_int_in_range(v, -2147483648, 2147483647)?;
            }
            S::XsdLong => validate_int_in_range(v, -9223372036854775808, 9223372036854775807)?,
            S::XsdUnsignedByte => validate_int_in_range(v, 0, 255)?,
            S::XsdUnsignedInt | S::DrawingElementId => validate_int_in_range(v, 0, 4294967295)?,
            S::XsdUnsignedShort => validate_int_in_range(v, 0, 65535)?,
            S::BubbleScale => validate_int_in_range(v, 0, 300)?,
            S::GapAmount => validate_int_in_range(v, 0, 500)?,
            S::Overlap => validate_int_in_range(v, -100, 100)?,
            S::LblOffset => validate_int_in_range(v, 0, 1000)?,
            S::Coordinate | S::CoordinateUnqualified => {
                validate_int_in_range(v, -27273042329600, 27273042316900)?;
            }
            S::PositiveCoordinate => validate_int_in_range(v, 0, 27273042316900)?,
            S::LineWidth => {
                validate_int_in_range(v, -2147483648, 2147483647)?;
                let n = v.integral().map_or(0, |i| i.saturated());
                if !(0..=20116800).contains(&n) {
                    return Err(Error::Value(percent1(
                        "value must be in range 0-20116800 inclusive (0-1584 points), got %d",
                        v,
                    )?));
                }
            }
            S::MarkerSize => validate_int_in_range(v, 2, 72)?,
            S::Style => validate_int_in_range(v, 1, 48)?,
            S::SlideId => validate_int_in_range(v, 256, 2147483647)?,
            S::SlideSizeCoordinate => {
                let n = validate_int(v)?.saturated();
                if !(914400..=51206400).contains(&n) {
                    return Err(Error::Value(format!(
                        "value must be in range(914400, 51206400) (1-56 inches), got {}",
                        percent_d(v)?
                    )));
                }
            }
            S::TextFontSize => validate_int_in_range(v, 100, 400000)?,
            S::TextIndentLevelType => validate_int_in_range(v, 0, 8)?,
            S::TextSpacingPoint => validate_int_in_range(v, 0, 20116800)?,
            S::Percentage => validate_float_in_range(v, -21474.83648, 21474.83647)?,
            S::PositiveFixedPercentage => validate_float_in_range(v, 0.0, 1.0)?,
            S::TextSpacingPercentOrPercentString => validate_float_in_range(v, 0.0, 132.0)?,
            S::TextFontScalePercentOrPercentString => {
                let n = validate_float(v)?.as_f64();
                if !(1.0..=100.0).contains(&n) && !n.is_nan() {
                    return Err(Error::Value(percent1(
                        "value must be in range 1.0..100.0 (percent), got %s",
                        v,
                    )?));
                }
            }
            S::HexColorRGB => {
                let s = validate_string(v)?;
                if s.chars().count() != 6 {
                    return Err(Error::Value(format!(
                        "RGB string must be six characters long, got '{s}'"
                    )));
                }
                if !is_hex_int(s) {
                    return Err(Error::Value(format!(
                        "RGB string must be valid hex string, got '{s}'"
                    )));
                }
            }
            S::BarDir => validate_members(v, &["bar", "col"])?,
            S::Direction => validate_members(v, &["horz", "vert"])?,
            S::Grouping => {
                validate_members(v, &["clustered", "percentStacked", "stacked", "standard"])?
            }
            S::LayoutMode => validate_members(v, &["edge", "factor"])?,
            S::Orientation => validate_members(v, &["maxMin", "minMax"])?,
            S::PlaceholderSize => validate_members(v, &["full", "half", "quarter"])?,
            S::TextWrappingType => validate_members(v, &["none", "square"])?,
            S::TargetMode => {
                let s = validate_string(v)?;
                if s != "External" && s != "Internal" {
                    return Err(Error::Value(format!(
                        "must be one of 'Internal' or 'External', got '{s}'"
                    )));
                }
            }
            S::UniversalMeasure => {
                return Err(Error::Attribute(
                    "type object 'ST_UniversalMeasure' has no attribute 'validate'".into(),
                ));
            }
            S::Enum(_) => {}
            _ => {
                validate_string(v)?;
            }
        }
        Ok(())
    }

    fn convert_to_xml(&self, v: &PyVal) -> Result<String> {
        let num = || v.number().unwrap_or(Num::Int(PyInt::Small(0)));
        Ok(match self {
            S::XsdBoolean => if v.py_eq(&PyVal::Bool(true)) {
                "1"
            } else {
                "0"
            }
            .into(),
            S::XsdDouble | S::AxisUnit => py_float_str(num().to_float()?),
            S::Angle => angle_units_mod(&num())?.to_string(),
            S::PositiveFixedAngle => match num() {
                Num::Int(i) => {
                    let r = i.rem_euclid(360);
                    let d = if i.is_neg() && r == 0 { 360 } else { r };
                    (d * DEGREE_INCREMENTS).to_string()
                }
                Num::Float(f) => {
                    let d = if f < 0.0 {
                        py_fmod(f, -360.0) + 360.0
                    } else if f > 0.0 {
                        py_fmod(f, 360.0)
                    } else {
                        f
                    };
                    int_text(&round_to_int(d * DEGREE_INCREMENTS as f64)?)?
                }
            },
            S::Percentage | S::PositiveFixedPercentage | S::TextSpacingPercentOrPercentString => {
                int_text(&round_to_int(num().to_float()? * 100000.0)?)?
            }
            S::TextFontScalePercentOrPercentString => {
                int_text(&float_to_int(num().to_float()? * 1000.0)?)?
            }
            S::TextSpacingPoint => match num() {
                Num::Int(i) => i.saturated().div_euclid(127).to_string(),
                Num::Float(f) => int_text(&float_to_int((f / 127.0).floor())?)?,
            },
            S::HexColorRGB => validate_string(v)?.to_uppercase(),
            S::XsdAnyUri
            | S::XsdId
            | S::XsdString
            | S::XsdToken
            | S::BarDir
            | S::ContentType
            | S::Direction
            | S::Extension
            | S::Grouping
            | S::LayoutMode
            | S::Orientation
            | S::PlaceholderSize
            | S::RelationshipId
            | S::TargetMode
            | S::TextTypeface
            | S::TextWrappingType => validate_string(v)?.to_owned(),
            _ => v.str()?,
        })
    }

    /// `to_xml(value)`.
    pub fn to_xml(&self, v: &PyVal) -> Result<String> {
        if let S::Enum(e) = self {
            return enum_to_xml(e, v);
        }
        self.validate(v)?;
        self.convert_to_xml(v)
    }
}

/// `cls(value)`: a member of `cls` itself, else the first member whose value equals it.
fn enum_lookup(e: &'static XmlEnum, v: &PyVal) -> Result<&'static EnumMember> {
    if let PyVal::Enum { cls, member } = v
        && std::ptr::eq(*cls, e)
    {
        return Ok(member);
    }
    if v.number().is_some()
        && let Some(m) = e
            .members
            .iter()
            .find(|m| v.py_eq(&PyVal::int(m.value as i128)))
    {
        return Ok(m);
    }
    let shown = v.repr()?;
    Err(Error::Value(format!("{shown} is not a valid {}", e.name)))
}

fn enum_to_xml(e: &'static XmlEnum, v: &PyVal) -> Result<String> {
    let member = enum_lookup(e, v)?;
    match member.xml {
        Some(x) if !x.is_empty() => Ok(x.to_owned()),
        _ => Err(Error::Value(format!(
            "{}.{} has no XML representation",
            e.name, member.name
        ))),
    }
}
