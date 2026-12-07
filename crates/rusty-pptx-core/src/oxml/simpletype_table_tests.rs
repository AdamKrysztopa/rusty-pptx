//! Boundary table for the simple types. Every expected text was produced by python-pptx 1.0.2's
//! `pptx.oxml.simpletypes` (`to_xml` and `convert_from_xml`) on the same inputs. T33b mutation
//! survivors of `simpletypes.rs`: the range ends, the enumerations' members and the unit tables.

use super::pyval::PyVal;
use super::simpletypes::SimpleType;
use crate::error::Error;

enum V {
    I(i128),
    F(f64),
    S(&'static str),
}

fn value(v: &V) -> PyVal {
    match v {
        V::I(i) => PyVal::int(*i),
        V::F(f) => PyVal::Float(*f),
        V::S(s) => PyVal::Str((*s).to_owned()),
    }
}

fn error_text(e: Error) -> String {
    match e {
        Error::Value(m) => format!("ValueError: {m}"),
        Error::Type(m) => format!("TypeError: {m}"),
        Error::Attribute(m) => format!("AttributeError: {m}"),
        Error::InvalidXml(m) => format!("InvalidXmlError: {m}"),
        Error::Key(k) => format!("KeyError: {}", crate::py::repr_str(&k)),
        other => panic!("{other:?}"),
    }
}

fn shown(r: crate::error::Result<PyVal>) -> String {
    match r {
        Ok(v) => {
            let kind = match &v {
                PyVal::Bool(_) => "bool",
                PyVal::Int(_) => "int",
                PyVal::Float(_) => "float",
                PyVal::Str(_) => "str",
                PyVal::Length { class, .. } => class.rsplit('.').next().unwrap(),
                other => panic!("{other:?}"),
            };
            format!("ok:{kind}:{}", v.repr().unwrap())
        }
        Err(e) => error_text(e),
    }
}

fn find(name: &str) -> SimpleType {
    SimpleType::by_name(name).unwrap_or_else(|| panic!("no simple type {name}"))
}

// Probe: scripts/probe_t33b_provenance.py calls each python-pptx 1.0.2 type's to_xml
// with the value in its row and checks its return or exception text.
#[test]
fn to_xml_matches_python_pptx_at_every_boundary() {
    let rows: &[(&str, V, &str)] = &[
        (
            "XsdInt",
            V::I(-2147483649),
            "ValueError: value must be in range -2147483648 to 2147483647 inclusive, got -2147483649",
        ),
        ("XsdInt", V::I(-2147483648), "ok:-2147483648"),
        ("XsdInt", V::I(2147483647), "ok:2147483647"),
        (
            "XsdInt",
            V::I(2147483648),
            "ValueError: value must be in range -2147483648 to 2147483647 inclusive, got 2147483648",
        ),
        (
            "ST_Coordinate32",
            V::I(-2147483649),
            "ValueError: value must be in range -2147483648 to 2147483647 inclusive, got -2147483649",
        ),
        ("ST_Coordinate32", V::I(-2147483648), "ok:-2147483648"),
        ("ST_Coordinate32", V::I(2147483647), "ok:2147483647"),
        (
            "ST_Coordinate32",
            V::I(2147483648),
            "ValueError: value must be in range -2147483648 to 2147483647 inclusive, got 2147483648",
        ),
        (
            "XsdLong",
            V::I(-9223372036854775809),
            "ValueError: value must be in range -9223372036854775808 to 9223372036854775807 inclusive, got -9223372036854775809",
        ),
        (
            "XsdLong",
            V::I(-9223372036854775808),
            "ok:-9223372036854775808",
        ),
        (
            "XsdLong",
            V::I(9223372036854775807),
            "ok:9223372036854775807",
        ),
        (
            "XsdLong",
            V::I(9223372036854775808),
            "ValueError: value must be in range -9223372036854775808 to 9223372036854775807 inclusive, got 9223372036854775808",
        ),
        (
            "XsdUnsignedByte",
            V::I(-1),
            "ValueError: value must be in range 0 to 255 inclusive, got -1",
        ),
        ("XsdUnsignedByte", V::I(0), "ok:0"),
        ("XsdUnsignedByte", V::I(255), "ok:255"),
        (
            "XsdUnsignedByte",
            V::I(256),
            "ValueError: value must be in range 0 to 255 inclusive, got 256",
        ),
        (
            "XsdUnsignedInt",
            V::I(-1),
            "ValueError: value must be in range 0 to 4294967295 inclusive, got -1",
        ),
        ("XsdUnsignedInt", V::I(0), "ok:0"),
        ("XsdUnsignedInt", V::I(4294967295), "ok:4294967295"),
        (
            "XsdUnsignedInt",
            V::I(4294967296),
            "ValueError: value must be in range 0 to 4294967295 inclusive, got 4294967296",
        ),
        (
            "ST_DrawingElementId",
            V::I(-1),
            "ValueError: value must be in range 0 to 4294967295 inclusive, got -1",
        ),
        ("ST_DrawingElementId", V::I(0), "ok:0"),
        ("ST_DrawingElementId", V::I(4294967295), "ok:4294967295"),
        (
            "ST_DrawingElementId",
            V::I(4294967296),
            "ValueError: value must be in range 0 to 4294967295 inclusive, got 4294967296",
        ),
        (
            "XsdUnsignedShort",
            V::I(-1),
            "ValueError: value must be in range 0 to 65535 inclusive, got -1",
        ),
        ("XsdUnsignedShort", V::I(0), "ok:0"),
        ("XsdUnsignedShort", V::I(65535), "ok:65535"),
        (
            "XsdUnsignedShort",
            V::I(65536),
            "ValueError: value must be in range 0 to 65535 inclusive, got 65536",
        ),
        (
            "ST_BubbleScale",
            V::I(-1),
            "ValueError: value must be in range 0 to 300 inclusive, got -1",
        ),
        ("ST_BubbleScale", V::I(0), "ok:0"),
        ("ST_BubbleScale", V::I(300), "ok:300"),
        (
            "ST_BubbleScale",
            V::I(301),
            "ValueError: value must be in range 0 to 300 inclusive, got 301",
        ),
        (
            "ST_GapAmount",
            V::I(-1),
            "ValueError: value must be in range 0 to 500 inclusive, got -1",
        ),
        ("ST_GapAmount", V::I(0), "ok:0"),
        ("ST_GapAmount", V::I(500), "ok:500"),
        (
            "ST_GapAmount",
            V::I(501),
            "ValueError: value must be in range 0 to 500 inclusive, got 501",
        ),
        (
            "ST_Overlap",
            V::I(-101),
            "ValueError: value must be in range -100 to 100 inclusive, got -101",
        ),
        ("ST_Overlap", V::I(-100), "ok:-100"),
        ("ST_Overlap", V::I(100), "ok:100"),
        (
            "ST_Overlap",
            V::I(101),
            "ValueError: value must be in range -100 to 100 inclusive, got 101",
        ),
        (
            "ST_LblOffset",
            V::I(-1),
            "ValueError: value must be in range 0 to 1000 inclusive, got -1",
        ),
        ("ST_LblOffset", V::I(0), "ok:0"),
        ("ST_LblOffset", V::I(1000), "ok:1000"),
        (
            "ST_LblOffset",
            V::I(1001),
            "ValueError: value must be in range 0 to 1000 inclusive, got 1001",
        ),
        (
            "ST_Coordinate",
            V::I(-27273042329601),
            "ValueError: value must be in range -27273042329600 to 27273042316900 inclusive, got -27273042329601",
        ),
        ("ST_Coordinate", V::I(-27273042329600), "ok:-27273042329600"),
        ("ST_Coordinate", V::I(27273042316900), "ok:27273042316900"),
        (
            "ST_Coordinate",
            V::I(27273042316901),
            "ValueError: value must be in range -27273042329600 to 27273042316900 inclusive, got 27273042316901",
        ),
        (
            "ST_CoordinateUnqualified",
            V::I(-27273042329601),
            "ValueError: value must be in range -27273042329600 to 27273042316900 inclusive, got -27273042329601",
        ),
        (
            "ST_CoordinateUnqualified",
            V::I(-27273042329600),
            "ok:-27273042329600",
        ),
        (
            "ST_CoordinateUnqualified",
            V::I(27273042316900),
            "ok:27273042316900",
        ),
        (
            "ST_CoordinateUnqualified",
            V::I(27273042316901),
            "ValueError: value must be in range -27273042329600 to 27273042316900 inclusive, got 27273042316901",
        ),
        (
            "ST_PositiveCoordinate",
            V::I(-1),
            "ValueError: value must be in range 0 to 27273042316900 inclusive, got -1",
        ),
        ("ST_PositiveCoordinate", V::I(0), "ok:0"),
        (
            "ST_PositiveCoordinate",
            V::I(27273042316900),
            "ok:27273042316900",
        ),
        (
            "ST_PositiveCoordinate",
            V::I(27273042316901),
            "ValueError: value must be in range 0 to 27273042316900 inclusive, got 27273042316901",
        ),
        (
            "ST_LineWidth",
            V::I(-1),
            "ValueError: value must be in range 0-20116800 inclusive (0-1584 points), got -1",
        ),
        ("ST_LineWidth", V::I(0), "ok:0"),
        ("ST_LineWidth", V::I(20116800), "ok:20116800"),
        (
            "ST_LineWidth",
            V::I(20116801),
            "ValueError: value must be in range 0-20116800 inclusive (0-1584 points), got 20116801",
        ),
        (
            "ST_MarkerSize",
            V::I(1),
            "ValueError: value must be in range 2 to 72 inclusive, got 1",
        ),
        ("ST_MarkerSize", V::I(2), "ok:2"),
        ("ST_MarkerSize", V::I(72), "ok:72"),
        (
            "ST_MarkerSize",
            V::I(73),
            "ValueError: value must be in range 2 to 72 inclusive, got 73",
        ),
        (
            "ST_Style",
            V::I(0),
            "ValueError: value must be in range 1 to 48 inclusive, got 0",
        ),
        ("ST_Style", V::I(1), "ok:1"),
        ("ST_Style", V::I(48), "ok:48"),
        (
            "ST_Style",
            V::I(49),
            "ValueError: value must be in range 1 to 48 inclusive, got 49",
        ),
        (
            "ST_SlideId",
            V::I(255),
            "ValueError: value must be in range 256 to 2147483647 inclusive, got 255",
        ),
        ("ST_SlideId", V::I(256), "ok:256"),
        ("ST_SlideId", V::I(2147483647), "ok:2147483647"),
        (
            "ST_SlideId",
            V::I(2147483648),
            "ValueError: value must be in range 256 to 2147483647 inclusive, got 2147483648",
        ),
        (
            "ST_SlideSizeCoordinate",
            V::I(914399),
            "ValueError: value must be in range(914400, 51206400) (1-56 inches), got 914399",
        ),
        ("ST_SlideSizeCoordinate", V::I(914400), "ok:914400"),
        ("ST_SlideSizeCoordinate", V::I(51206400), "ok:51206400"),
        (
            "ST_SlideSizeCoordinate",
            V::I(51206401),
            "ValueError: value must be in range(914400, 51206400) (1-56 inches), got 51206401",
        ),
        (
            "ST_TextFontSize",
            V::I(99),
            "ValueError: value must be in range 100 to 400000 inclusive, got 99",
        ),
        ("ST_TextFontSize", V::I(100), "ok:100"),
        ("ST_TextFontSize", V::I(400000), "ok:400000"),
        (
            "ST_TextFontSize",
            V::I(400001),
            "ValueError: value must be in range 100 to 400000 inclusive, got 400001",
        ),
        (
            "ST_TextIndentLevelType",
            V::I(-1),
            "ValueError: value must be in range 0 to 8 inclusive, got -1",
        ),
        ("ST_TextIndentLevelType", V::I(0), "ok:0"),
        ("ST_TextIndentLevelType", V::I(8), "ok:8"),
        (
            "ST_TextIndentLevelType",
            V::I(9),
            "ValueError: value must be in range 0 to 8 inclusive, got 9",
        ),
        (
            "ST_TextSpacingPoint",
            V::I(-1),
            "ValueError: value must be in range 0 to 20116800 inclusive, got -1",
        ),
        ("ST_TextSpacingPoint", V::I(0), "ok:0"),
        ("ST_TextSpacingPoint", V::I(20116800), "ok:158400"),
        (
            "ST_TextSpacingPoint",
            V::I(20116801),
            "ValueError: value must be in range 0 to 20116800 inclusive, got 20116801",
        ),
        ("ST_TextSpacingPoint", V::I(254), "ok:2"),
        ("ST_TextSpacingPoint", V::I(127), "ok:1"),
        ("ST_TextSpacingPoint", V::I(126), "ok:0"),
        ("ST_Percentage", V::F(-21474.83648), "ok:-2147483648"),
        ("ST_Percentage", V::F(21474.83647), "ok:2147483647"),
        (
            "ST_Percentage",
            V::F(-21474.83649),
            "ValueError: value must be in range -21474.83648 to 21474.83647 inclusive, got -21474.83649",
        ),
        (
            "ST_Percentage",
            V::F(21474.83648),
            "ValueError: value must be in range -21474.83648 to 21474.83647 inclusive, got 21474.83648",
        ),
        ("ST_Percentage", V::F(0.5), "ok:50000"),
        ("ST_Percentage", V::I(1), "ok:100000"),
        ("ST_PositiveFixedPercentage", V::F(0.0), "ok:0"),
        ("ST_PositiveFixedPercentage", V::F(1.0), "ok:100000"),
        (
            "ST_PositiveFixedPercentage",
            V::F(-0.0001),
            "ValueError: value must be in range 0.0 to 1.0 inclusive, got -0.0001",
        ),
        (
            "ST_PositiveFixedPercentage",
            V::F(1.0001),
            "ValueError: value must be in range 0.0 to 1.0 inclusive, got 1.0001",
        ),
        ("ST_PositiveFixedPercentage", V::F(0.25), "ok:25000"),
        ("ST_PositiveFixedPercentage", V::F(0.333335), "ok:33334"),
        ("ST_TextSpacingPercentOrPercentString", V::F(0.0), "ok:0"),
        (
            "ST_TextSpacingPercentOrPercentString",
            V::F(132.0),
            "ok:13200000",
        ),
        (
            "ST_TextSpacingPercentOrPercentString",
            V::F(-0.1),
            "ValueError: value must be in range 0.0 to 132.0 inclusive, got -0.1",
        ),
        (
            "ST_TextSpacingPercentOrPercentString",
            V::F(132.1),
            "ValueError: value must be in range 0.0 to 132.0 inclusive, got 132.1",
        ),
        (
            "ST_TextSpacingPercentOrPercentString",
            V::F(1.5),
            "ok:150000",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(1.0),
            "ok:1000",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(100.0),
            "ok:100000",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(0.99),
            "ValueError: value must be in range 1.0..100.0 (percent), got 0.99",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(100.01),
            "ValueError: value must be in range 1.0..100.0 (percent), got 100.01",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(50.5),
            "ok:50500",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            V::F(f64::NAN),
            "ValueError: cannot convert float NaN to integer",
        ),
        ("ST_HexColorRGB", V::S("ff00aa"), "ok:FF00AA"),
        ("ST_HexColorRGB", V::S("FF00AA"), "ok:FF00AA"),
        (
            "ST_HexColorRGB",
            V::S("ff00a"),
            "ValueError: RGB string must be six characters long, got 'ff00a'",
        ),
        (
            "ST_HexColorRGB",
            V::S("ff00aaa"),
            "ValueError: RGB string must be six characters long, got 'ff00aaa'",
        ),
        (
            "ST_HexColorRGB",
            V::S("gg0000"),
            "ValueError: RGB string must be valid hex string, got 'gg0000'",
        ),
        ("ST_HexColorRGB", V::S("0x1234"), "ok:0X1234"),
        ("ST_HexColorRGB", V::S("1_2_34"), "ok:1_2_34"),
        (
            "ST_HexColorRGB",
            V::S("_12345"),
            "ValueError: RGB string must be valid hex string, got '_12345'",
        ),
        (
            "ST_HexColorRGB",
            V::S("12345_"),
            "ValueError: RGB string must be valid hex string, got '12345_'",
        ),
        ("ST_HexColorRGB", V::S("+12345"), "ok:+12345"),
        ("ST_HexColorRGB", V::S("-12345"), "ok:-12345"),
        ("ST_HexColorRGB", V::S(" 12345"), "ok: 12345"),
        (
            "ST_HexColorRGB",
            V::S("12 345"),
            "ValueError: RGB string must be valid hex string, got '12 345'",
        ),
        ("ST_BarDir", V::S("bar"), "ok:bar"),
        ("ST_BarDir", V::S("col"), "ok:col"),
        (
            "ST_BarDir",
            V::S("row"),
            "ValueError: must be one of ('bar', 'col'), got 'row'",
        ),
        ("ST_Direction", V::S("horz"), "ok:horz"),
        ("ST_Direction", V::S("vert"), "ok:vert"),
        (
            "ST_Direction",
            V::S("x"),
            "ValueError: must be one of ('horz', 'vert'), got 'x'",
        ),
        ("ST_Grouping", V::S("clustered"), "ok:clustered"),
        ("ST_Grouping", V::S("percentStacked"), "ok:percentStacked"),
        ("ST_Grouping", V::S("stacked"), "ok:stacked"),
        ("ST_Grouping", V::S("standard"), "ok:standard"),
        (
            "ST_Grouping",
            V::S("x"),
            "ValueError: must be one of ('clustered', 'percentStacked', 'stacked', 'standard'), got 'x'",
        ),
        ("ST_LayoutMode", V::S("edge"), "ok:edge"),
        ("ST_LayoutMode", V::S("factor"), "ok:factor"),
        (
            "ST_LayoutMode",
            V::S("x"),
            "ValueError: must be one of ('edge', 'factor'), got 'x'",
        ),
        ("ST_Orientation", V::S("maxMin"), "ok:maxMin"),
        ("ST_Orientation", V::S("minMax"), "ok:minMax"),
        (
            "ST_Orientation",
            V::S("x"),
            "ValueError: must be one of ('maxMin', 'minMax'), got 'x'",
        ),
        ("ST_PlaceholderSize", V::S("full"), "ok:full"),
        ("ST_PlaceholderSize", V::S("half"), "ok:half"),
        ("ST_PlaceholderSize", V::S("quarter"), "ok:quarter"),
        (
            "ST_PlaceholderSize",
            V::S("x"),
            "ValueError: must be one of ('full', 'half', 'quarter'), got 'x'",
        ),
        ("ST_TextWrappingType", V::S("none"), "ok:none"),
        ("ST_TextWrappingType", V::S("square"), "ok:square"),
        (
            "ST_TextWrappingType",
            V::S("x"),
            "ValueError: must be one of ('none', 'square'), got 'x'",
        ),
        ("ST_TargetMode", V::S("External"), "ok:External"),
        ("ST_TargetMode", V::S("Internal"), "ok:Internal"),
        (
            "ST_TargetMode",
            V::S("external"),
            "ValueError: must be one of 'Internal' or 'External', got 'external'",
        ),
        (
            "ST_TargetMode",
            V::S("x"),
            "ValueError: must be one of 'Internal' or 'External', got 'x'",
        ),
        ("ST_Angle", V::I(0), "ok:0"),
        ("ST_Angle", V::I(90), "ok:5400000"),
        ("ST_Angle", V::I(-90), "ok:16200000"),
        ("ST_Angle", V::I(360), "ok:0"),
        ("ST_Angle", V::I(361), "ok:60000"),
        ("ST_Angle", V::F(90.5), "ok:5430000"),
        ("ST_Angle", V::F(-0.5), "ok:21570000"),
        ("ST_Angle", V::I(720), "ok:0"),
        ("ST_PositiveFixedAngle", V::I(0), "ok:0"),
        ("ST_PositiveFixedAngle", V::I(90), "ok:5400000"),
        ("ST_PositiveFixedAngle", V::I(-90), "ok:16200000"),
        ("ST_PositiveFixedAngle", V::I(-360), "ok:21600000"),
        ("ST_PositiveFixedAngle", V::I(360), "ok:0"),
        ("ST_PositiveFixedAngle", V::I(450), "ok:5400000"),
        ("ST_PositiveFixedAngle", V::F(90.5), "ok:5430000"),
        ("ST_PositiveFixedAngle", V::F(-0.5), "ok:21570000"),
        ("ST_PositiveFixedAngle", V::F(0.0), "ok:0"),
        ("ST_PositiveFixedAngle", V::F(-360.0), "ok:21600000"),
        ("ST_PositiveFixedAngle", V::F(359.99999), "ok:21599999"),
        ("XsdBoolean", V::I(1), "ok:1"),
        ("XsdBoolean", V::I(0), "ok:0"),
        (
            "XsdBoolean",
            V::S("x"),
            "TypeError: only True or False (and possibly None) may be assigned, got 'x'",
        ),
        ("XsdDouble", V::F(1.5), "ok:1.5"),
        ("XsdDouble", V::I(2), "ok:2.0"),
        ("XsdDouble", V::F(1e+22), "ok:1e+22"),
        ("XsdDouble", V::F(f64::INFINITY), "ok:inf"),
        ("ST_AxisUnit", V::F(0.5), "ok:0.5"),
        ("ST_AxisUnit", V::I(1), "ok:1.0"),
        (
            "ST_AxisUnit",
            V::F(0.0),
            "ValueError: must be positive numeric value, got 0.0",
        ),
        (
            "ST_AxisUnit",
            V::F(-1.0),
            "ValueError: must be positive numeric value, got -1.0",
        ),
        ("XsdString", V::S("a"), "ok:a"),
        (
            "XsdString",
            V::I(1),
            "TypeError: value must be a string, got <class 'int'>",
        ),
        ("XsdToken", V::S("a b"), "ok:a b"),
        (
            "XsdToken",
            V::I(1),
            "TypeError: value must be a string, got <class 'int'>",
        ),
        (
            "ST_UniversalMeasure",
            V::S("1in"),
            "AttributeError: type object 'ST_UniversalMeasure' has no attribute 'validate'",
        ),
        ("ST_PositiveFixedAngle", V::F(450.0), "ok:5400000"),
        ("ST_PositiveFixedAngle", V::F(-450.0), "ok:16200000"),
        ("ST_PositiveFixedAngle", V::F(720.0), "ok:0"),
        ("ST_PositiveFixedAngle", V::F(-720.5), "ok:21570000"),
    ];
    for (name, v, want) in rows {
        let got = match find(name).to_xml(&value(v)) {
            Ok(x) => format!("ok:{x}"),
            Err(e) => error_text(e),
        };
        assert_eq!(&got, want, "{name}.to_xml");
    }
}

// Probe: scripts/probe_t33b_provenance.py calls each python-pptx 1.0.2 type's
// convert_from_xml with its row's text and checks the result type, repr or exception.
#[test]
fn from_xml_matches_python_pptx() {
    let rows: &[(&str, &str, &str)] = &[
        ("XsdBoolean", "1", "ok:bool:True"),
        ("XsdBoolean", "true", "ok:bool:True"),
        ("XsdBoolean", "0", "ok:bool:False"),
        ("XsdBoolean", "false", "ok:bool:False"),
        (
            "XsdBoolean",
            "x",
            "InvalidXmlError: value must be one of '1', '0', 'true' or 'false', got 'x'",
        ),
        ("XsdDouble", "1.5", "ok:float:1.5"),
        (
            "XsdDouble",
            "x",
            "ValueError: could not convert string to float: 'x'",
        ),
        ("XsdInt", "12", "ok:int:12"),
        ("XsdInt", "-3", "ok:int:-3"),
        (
            "XsdInt",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_Angle", "0", "ok:float:0.0"),
        ("ST_Angle", "5400000", "ok:float:90.0"),
        ("ST_Angle", "-5400000", "ok:float:270.0"),
        ("ST_Angle", "21600000", "ok:float:0.0"),
        ("ST_Angle", "21600001", "ok:float:1.6666666666666667e-05"),
        (
            "ST_Angle",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_PositiveFixedAngle", "5400000", "ok:float:90.0"),
        ("ST_PositiveFixedAngle", "-1", "ok:float:359.9999833333333"),
        ("ST_PositiveFixedAngle", "21600000", "ok:float:0.0"),
        ("ST_BubbleScale", "50", "ok:int:50"),
        ("ST_BubbleScale", "50%", "ok:int:50"),
        (
            "ST_BubbleScale",
            "x%",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_GapAmount", "150", "ok:int:150"),
        ("ST_GapAmount", "150%", "ok:int:150"),
        ("ST_Overlap", "-20", "ok:int:-20"),
        ("ST_Overlap", "-20%", "ok:int:-20"),
        ("ST_LblOffset", "100", "ok:int:100"),
        ("ST_LblOffset", "100%", "ok:int:100"),
        (
            "ST_LblOffset",
            "1%0",
            "ValueError: invalid literal for int() with base 10: '1%0'",
        ),
        ("ST_Coordinate", "914400", "ok:Emu:914400"),
        ("ST_Coordinate", "1in", "ok:Emu:914400"),
        ("ST_Coordinate", "2.5cm", "ok:Emu:900000"),
        ("ST_Coordinate", "3mm", "ok:Emu:108000"),
        ("ST_Coordinate", "12pt", "ok:Emu:152400"),
        ("ST_Coordinate", "1pc", "ok:Emu:152400"),
        ("ST_Coordinate", "1pi", "ok:Emu:152400"),
        (
            "ST_Coordinate",
            "1xx",
            "ValueError: invalid literal for int() with base 10: '1xx'",
        ),
        (
            "ST_Coordinate",
            "p",
            "ValueError: could not convert string to float: ''",
        ),
        (
            "ST_Coordinate",
            "i",
            "ValueError: could not convert string to float: ''",
        ),
        ("ST_Coordinate32", "914400", "ok:Emu:914400"),
        ("ST_Coordinate32", "1in", "ok:Emu:914400"),
        (
            "ST_Coordinate32",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_Coordinate32Unqualified", "914400", "ok:Emu:914400"),
        ("ST_PositiveCoordinate", "914400", "ok:Emu:914400"),
        ("ST_SlideSizeCoordinate", "9144000", "ok:Emu:9144000"),
        ("ST_Percentage", "50000", "ok:float:0.5"),
        ("ST_Percentage", "50%", "ok:float:0.5"),
        ("ST_Percentage", "12.5%", "ok:float:0.125"),
        (
            "ST_Percentage",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_PositiveFixedPercentage", "100000", "ok:float:1.0"),
        ("ST_PositiveFixedPercentage", "25%", "ok:float:0.25"),
        (
            "ST_TextSpacingPercentOrPercentString",
            "100000",
            "ok:float:1.0",
        ),
        (
            "ST_TextSpacingPercentOrPercentString",
            "150%",
            "ok:float:1.5",
        ),
        (
            "ST_TextSpacingPercentOrPercentString",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            "62500",
            "ok:float:62.5",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            "62.5%",
            "ok:float:62.5",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            "100%",
            "ok:float:100.0",
        ),
        (
            "ST_TextFontScalePercentOrPercentString",
            "x",
            "ValueError: invalid literal for int() with base 10: 'x'",
        ),
        ("ST_TextSpacingPoint", "1200", "ok:Centipoints:152400"),
        ("ST_TextSpacingPoint", "0", "ok:Centipoints:0"),
        ("ST_UniversalMeasure", "1in", "ok:Emu:914400"),
        ("ST_UniversalMeasure", "2.5cm", "ok:Emu:900000"),
        ("ST_UniversalMeasure", "3mm", "ok:Emu:108000"),
        ("ST_UniversalMeasure", "12pt", "ok:Emu:152400"),
        ("ST_UniversalMeasure", "1pc", "ok:Emu:152400"),
        ("ST_UniversalMeasure", "1pi", "ok:Emu:152400"),
        ("ST_UniversalMeasure", "1xx", "KeyError: 'xx'"),
        ("ST_UniversalMeasure", "1.5in", "ok:Emu:1371600"),
        (
            "ST_UniversalMeasure",
            "x",
            "ValueError: could not convert string to float: ''",
        ),
        ("XsdString", "a", "ok:str:'a'"),
    ];
    for (name, text, want) in rows {
        assert_eq!(
            &shown(find(name).from_xml(text)),
            want,
            "{name}.from_xml({text:?})"
        );
    }
}
