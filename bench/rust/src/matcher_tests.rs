use super::*;

fn count(patterns: &[(&str, bool)], payload: &[u8]) -> Vec<u64> {
    let aliases = patterns
        .iter()
        .enumerate()
        .map(|(brand, &(p, case_sensitive))| Alias {
            brand,
            pattern: p.bytes().map(space).collect(),
            case_sensitive,
        })
        .collect();
    let mut counts = vec![0; patterns.len()];
    TestMatcher::build(aliases)
        .unwrap()
        .count(payload, &mut counts);
    counts
}

#[test]
fn boundaries() {
    assert_eq!(
        count(
            &[("Stripe", false)],
            "Stripe’s striped _stripe stripe2".as_bytes()
        ),
        [1]
    );
    assert_eq!(
        count(&[("Red Hat", false), ("Hatch", false)], b"bored hatch"),
        [0, 1]
    );
    assert_eq!(
        count(
            &[("stripe.com", false)],
            b"dashboard.stripe.com mystripe.com stripe.community"
        ),
        [1]
    );
}

#[test]
fn whitespace_and_case() {
    assert_eq!(count(&[("Google Analytics",false), ("Google Analytics",true)],
        b"Google\nAnalytics GOOGLE\tAnalytics Google\rAnalytics Google  Analytics Google\xc2\xa0Analytics"), [3,2]);
}

#[test]
fn overlapping_spans_and_terminals() {
    assert_eq!(
        count(
            &[("A", false), ("A B", false), ("B C", false), ("a b", true)],
            b"a b c A B"
        ),
        [2, 2, 1, 1]
    );
}
