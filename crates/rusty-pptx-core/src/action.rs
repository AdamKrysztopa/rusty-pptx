//! `pptx.oxml.action.CT_Hyperlink`: the verb and the query fields of a `ppaction://` URL.

/// The host portion of the URL in the `action` attribute: `url.split("?")[0][11:]`.
pub fn action_verb(url: &str) -> String {
    let head = url.split('?').next().unwrap_or("");
    head.chars().skip(11).collect()
}

/// The `key=value` pieces of the query, each already split on `=`; `None` when the URL has no
/// `?`. Pairs are returned as split so the caller's `dict()` fails on a malformed one as upstream's
/// does.
pub fn action_pairs(url: &str) -> Option<Vec<Vec<String>>> {
    let query = url.split('?').nth(1)?;
    Some(
        query
            .split('&')
            .map(|pair| pair.split('=').map(str::to_owned).collect())
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn verb_is_the_text_after_the_protocol_and_before_the_query() {
        assert_eq!(action_verb("ppaction://hlinksldjump"), "hlinksldjump");
        assert_eq!(
            action_verb("ppaction://customshow?id=0&return=true"),
            "customshow"
        );
        assert_eq!(action_verb("ppaction://"), "");
    }

    #[test]
    fn verb_counts_characters_not_bytes() {
        assert_eq!(action_verb("ppaction://żółw"), "żółw");
        assert_eq!(action_verb("żżżżżżżżżżżx"), "x");
    }

    #[test]
    fn verb_of_a_short_or_empty_url_is_empty() {
        assert_eq!(action_verb(""), "");
        assert_eq!(action_verb("abc"), "");
        assert_eq!(action_verb("?abcdefghijklmnop"), "");
    }

    #[test]
    fn only_the_first_query_piece_is_read() {
        assert_eq!(action_pairs("ppaction://x?a=1&b=2?c=3").unwrap().len(), 2);
    }

    #[test]
    fn no_question_mark_gives_no_fields() {
        assert_eq!(action_pairs("ppaction://hlinkshowjump"), None);
        assert_eq!(action_pairs(""), None);
    }

    // Probe 2026-11-22: python-pptx 1.0.2 src/pptx/oxml/action.py:18, CT_Hyperlink.action_fields
    // over these actions; the same inputs run through both implementations in
    // tests/oracle/scenarios/test_action.py::scn_hlink_element_members.
    #[test]
    fn fields_are_split_like_python() {
        let pairs = action_pairs("ppaction://customshow?id=0&return=true").unwrap();
        assert_eq!(pairs, vec![vec!["id", "0"], vec!["return", "true"]]);
        assert_eq!(action_pairs("x?").unwrap(), vec![vec![""]]);
        assert_eq!(action_pairs("x?a=b=c").unwrap(), vec![vec!["a", "b", "c"]]);
        assert_eq!(action_pairs("x?jump").unwrap(), vec![vec!["jump"]]);
        assert_eq!(action_pairs("x?=").unwrap(), vec![vec!["", ""]]);
    }
}
