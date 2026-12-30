use aho_corasick::{AhoCorasick, MatchKind};
use mention_gap::{Alias, Matcher, is_word, main_for, space};
use std::{borrow::Cow, process::ExitCode};

struct R1 {
    aliases: Vec<Alias>,
    automaton: AhoCorasick,
}

impl Matcher for R1 {
    fn build(aliases: Vec<Alias>) -> Result<Self, String> {
        let automaton = AhoCorasick::builder()
            .match_kind(MatchKind::Standard)
            .ascii_case_insensitive(true)
            .build(aliases.iter().map(|a| &a.pattern))
            .map_err(|e| e.to_string())?;
        Ok(Self { aliases, automaton })
    }

    fn count(&self, payload: &[u8], counts: &mut [u64]) {
        let text: Cow<'_, [u8]> = if payload.iter().any(|&b| space(b) != b) {
            Cow::Owned(payload.iter().copied().map(space).collect())
        } else {
            Cow::Borrowed(payload)
        };
        for hit in self.automaton.find_overlapping_iter(&text) {
            let (start, end) = (hit.start(), hit.end());
            if (start == 0 || !is_word(payload[start - 1]))
                && (end == payload.len() || !is_word(payload[end]))
            {
                let alias = &self.aliases[hit.pattern().as_usize()];
                if alias.accepts(&payload[start..end]) {
                    counts[alias.brand] += 1;
                }
            }
        }
    }
}

fn main() -> ExitCode {
    main_for::<R1>()
}

#[cfg(test)]
type TestMatcher = R1;

#[cfg(test)]
#[path = "../matcher_tests.rs"]
mod tests;
