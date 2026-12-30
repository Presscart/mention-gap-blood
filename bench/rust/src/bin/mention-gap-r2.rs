use mention_gap::{Alias, Matcher, is_word, main_for, space};
use std::process::ExitCode;

struct R2 {
    // State zero is the root, and zero in a transition slot means no edge.
    transitions: Vec<[u32; 256]>,
    terminals: Vec<Vec<Alias>>,
}

#[inline]
fn symbol(byte: u8) -> usize {
    space(byte).to_ascii_lowercase() as usize
}

impl Matcher for R2 {
    fn build(aliases: Vec<Alias>) -> Result<Self, String> {
        let mut transitions = vec![[0; 256]];
        let mut terminals = vec![Vec::new()];
        for alias in aliases {
            let mut state = 0;
            for &byte in &alias.pattern {
                let key = symbol(byte);
                if transitions[state][key] == 0 {
                    transitions[state][key] =
                        u32::try_from(transitions.len()).map_err(|_| "trie too large")?;
                    transitions.push([0; 256]);
                    terminals.push(Vec::new());
                }
                state = transitions[state][key] as usize;
            }
            terminals[state].push(alias);
        }
        Ok(Self {
            transitions,
            terminals,
        })
    }

    fn count(&self, payload: &[u8], counts: &mut [u64]) {
        let mut in_word = false;
        for (start, &byte) in payload.iter().enumerate() {
            let anchor = !in_word && is_word(byte);
            in_word = is_word(byte);
            if !anchor {
                continue;
            }
            let mut state = 0;
            for end in start..payload.len() {
                state = self.transitions[state][symbol(payload[end])] as usize;
                if state == 0 {
                    break;
                }
                if end + 1 == payload.len() || !is_word(payload[end + 1]) {
                    for alias in &self.terminals[state] {
                        if alias.accepts(&payload[start..=end]) {
                            counts[alias.brand] += 1;
                        }
                    }
                }
            }
        }
    }
}

fn main() -> ExitCode {
    main_for::<R2>()
}

#[cfg(test)]
type TestMatcher = R2;

#[cfg(test)]
#[path = "../matcher_tests.rs"]
mod tests;
