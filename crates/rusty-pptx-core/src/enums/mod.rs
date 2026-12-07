//! The `pptx.enum` enumerations as Rust types, generated from python-pptx 1.0.2.

mod generated;

pub use generated::*;

use crate::error::{Error, Result};

/// A member of one `pptx.enum` class. `MEMBERS` lists the canonical members (aliases excluded)
/// in definition order, which is the iteration order of the Python class.
pub trait PptxEnum: Copy + Eq + 'static {
    const CLASS: EnumClass;
    const MEMBERS: &'static [Self];

    /// Position in `MEMBERS`.
    fn index(self) -> usize;

    fn name(self) -> &'static str;
}

/// `BaseEnum` and `BaseXmlEnum` members: an `int` value from the MS API enumeration.
pub trait IntEnum: PptxEnum {
    fn value(self) -> i32;

    /// The member `cls(value)` returns, if any.
    fn from_value(value: i64) -> Option<Self>;
}

/// `BaseXmlEnum` members, which may map an XML attribute value.
pub trait XmlEnum: IntEnum {
    /// `None` where upstream's `xml_value` is `""` or `None`.
    fn xml_value(self) -> Option<&'static str>;

    /// `cls.from_xml(xml_value)` on success: the first member, in definition order, mapping it.
    /// The empty string never maps. Upstream's failure message quotes `repr(xml_value)`, which
    /// the binding formats.
    fn from_xml(xml_value: &str) -> Option<Self>;

    /// `cls.to_xml(member)`.
    fn to_xml(self) -> Result<&'static str> {
        self.xml_value().ok_or_else(|| {
            Error::Value(format!(
                "{}.{} has no XML representation",
                Self::CLASS.name(),
                self.name()
            ))
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn class_table_is_complete() {
        assert_eq!(EnumClass::ALL.len(), 25);
        let members: usize = EnumClass::ALL.iter().map(|c| c.member_count()).sum();
        assert_eq!(members, 713);
        assert_eq!(EnumClass::MsoVerticalAnchor.module(), "text");
        assert_eq!(EnumClass::MsoVerticalAnchor.name(), "MSO_VERTICAL_ANCHOR");
        assert_eq!(EnumClass::ProgId.member_count(), ProgId::MEMBERS.len());
    }

    #[test]
    fn members_are_indexed_in_definition_order() {
        for (i, m) in MsoVerticalAnchor::MEMBERS.iter().enumerate() {
            assert_eq!(m.index(), i);
        }
        assert_eq!(MsoVerticalAnchor::MEMBERS[0].name(), "TOP");
        assert_eq!(
            MsoVerticalAnchor::MEMBERS.len(),
            EnumClass::MsoVerticalAnchor.member_count()
        );
    }

    #[test]
    fn value_lookup_matches_upstream() {
        assert_eq!(MsoVerticalAnchor::Middle.value(), 3);
        assert_eq!(
            MsoVerticalAnchor::from_value(3),
            Some(MsoVerticalAnchor::Middle)
        );
        assert_eq!(
            MsoVerticalAnchor::from_value(-2),
            Some(MsoVerticalAnchor::Mixed)
        );
        assert_eq!(MsoVerticalAnchor::from_value(99), None);
        assert_eq!(PpActionType::EndShow.value(), 6);
    }

    #[test]
    fn aliases_resolve_to_the_canonical_member() {
        assert_eq!(PpMediaType::from_value(1), Some(PpMediaType::Other));
        assert!(!PpMediaType::MEMBERS.iter().any(|m| m.name() == "SOUND"));
    }

    #[test]
    fn xml_round_trip_and_failures() {
        assert_eq!(MsoVerticalAnchor::Middle.to_xml().unwrap(), "ctr");
        assert_eq!(
            MsoVerticalAnchor::from_xml("ctr"),
            Some(MsoVerticalAnchor::Middle)
        );
        assert_eq!(MsoVerticalAnchor::from_xml(""), None);
        assert_eq!(MsoVerticalAnchor::from_xml("bogus"), None);
        let err = MsoVerticalAnchor::Mixed.to_xml().unwrap_err();
        assert_eq!(
            err.to_string(),
            "MSO_VERTICAL_ANCHOR.MIXED has no XML representation"
        );
        assert!(matches!(err, Error::Value(_)));
    }

    #[test]
    fn from_xml_takes_the_first_member_mapping_a_value() {
        for class_members in [MsoAutoShapeType::MEMBERS] {
            for m in class_members {
                if let Some(x) = m.xml_value() {
                    let first = class_members
                        .iter()
                        .find(|o| o.xml_value() == Some(x))
                        .copied();
                    assert_eq!(MsoAutoShapeType::from_xml(x), first);
                }
            }
        }
    }

    #[test]
    fn prog_id_is_string_valued_with_metadata() {
        assert_eq!(ProgId::Xlsx.value(), "XLSX");
        assert_eq!(ProgId::from_value("PPTX"), Some(ProgId::Pptx));
        assert_eq!(ProgId::from_value("pptx"), None);
        assert_eq!(ProgId::Docx.prog_id(), "Word.Document.12");
        assert_eq!(ProgId::Xlsx.icon_filename(), "xlsx-icon.emf");
        assert_eq!(ProgId::Pptx.width(), 965200);
        assert_eq!(ProgId::Pptx.height(), 609600);
    }
}
