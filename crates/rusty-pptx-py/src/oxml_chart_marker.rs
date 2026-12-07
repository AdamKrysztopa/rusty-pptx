//! The hand-written members of `CT_Marker` (`pptx.oxml.chart.marker`).

use crate::oxml_hand::Hand;

pub(crate) fn lookup_own(class: &str, name: &str) -> Option<Hand> {
    Some(match (class, name) {
        ("CT_Marker", "size_val" | "symbol_val") => Hand::Engine { settable: false },
        _ => return None,
    })
}
