use super::{is_word, normalize_host};
use serde::Deserialize;
use std::{collections::HashSet, fs};

#[derive(Deserialize, Hash, PartialEq, Eq)]
struct Pattern {
    pattern: String,
    #[serde(default)]
    case_sensitive: bool,
}

#[derive(Deserialize)]
struct Brand {
    name: String,
    aliases: Vec<Pattern>,
    #[serde(default)]
    owned_domains: Vec<String>,
}

#[derive(Default, Deserialize)]
struct Brands {
    focal_brand: Option<String>,
    brands: Vec<Brand>,
}

pub struct Alias {
    pub brand: usize,
    pub pattern: Vec<u8>,
    pub case_sensitive: bool,
}

impl Alias {
    pub fn accepts(&self, matched: &[u8]) -> bool {
        !self.case_sensitive
            || matched
                .iter()
                .copied()
                .map(super::space)
                .eq(self.pattern.iter().copied())
    }
}

pub(crate) struct Config {
    pub names: Vec<String>,
    pub focal: Option<usize>,
    pub lang: String,
    pub include_self: bool,
    pub excluded: HashSet<String>,
    pub top: usize,
    pub min_competitors: usize,
    pub threads: usize,
    pub inputs: Vec<String>,
    pub out_json: Option<String>,
    pub out_md: Option<String>,
    pub format: String,
}

fn sugar(spec: &str) -> Brand {
    let (name, patterns) = match spec.split_once('=') {
        Some((name, patterns)) => (name, patterns.split('|').collect::<Vec<_>>()),
        None => (spec, vec![spec]),
    };
    let owned_domains = patterns
        .iter()
        .copied()
        .filter(|p| p.contains('.') && normalize_host(p).is_some())
        .map(str::to_owned)
        .collect();
    let aliases = patterns
        .into_iter()
        .map(|p| Pattern {
            pattern: p.to_owned(),
            case_sensitive: false,
        })
        .collect();
    Brand {
        name: name.into(),
        aliases,
        owned_domains,
    }
}

fn number(s: &str) -> Result<usize, String> {
    if s.as_bytes().iter().all(u8::is_ascii_digit) {
        if let Ok(n) = s.parse() {
            return Ok(n);
        }
    }
    Err(format!("invalid integer {s:?}"))
}

impl Config {
    pub fn parse(args: impl Iterator<Item = String>) -> Result<(Self, Vec<Alias>), String> {
        let mut options = Self {
            names: vec![],
            focal: None,
            lang: "any".into(),
            include_self: false,
            excluded: HashSet::new(),
            top: 50,
            min_competitors: 1,
            threads: 1,
            inputs: vec![],
            out_json: None,
            out_md: None,
            format: "json".into(),
        };
        let mut config = Brands::default();
        let mut file = None;
        let mut args = args;
        while let Some(arg) = args.next() {
            let mut value = || {
                args.next()
                    .ok_or_else(|| format!("missing value for {arg}"))
            };
            match arg.as_str() {
                "--brands-file" => {
                    if file.replace(value()?).is_some() {
                        return Err("duplicate --brands-file".into());
                    }
                }
                "--brand" | "--competitor" => {
                    let brand = sugar(&value()?);
                    if arg == "--brand" && config.focal_brand.is_none() {
                        config.focal_brand = Some(brand.name.clone());
                    }
                    config.brands.push(brand);
                }
                "--competitors" => config.brands.extend(value()?.split(',').map(sugar)),
                "--exclude-domain" => {
                    let host = normalize_host(&value()?).ok_or("invalid excluded domain")?;
                    options.excluded.insert(host);
                }
                "--include-self" => options.include_self = true,
                "--lang" => options.lang = value()?.to_ascii_lowercase(),
                "--threads" => options.threads = number(&value()?)?,
                "--top" => options.top = number(&value()?)?,
                "--min-competitors" => options.min_competitors = number(&value()?)?,
                "--out-json" => options.out_json = Some(value()?),
                "--out-md" => options.out_md = Some(value()?),
                "--format" => options.format = value()?,
                "--" => {
                    options.inputs.extend(args);
                    break;
                }
                "-" => options.inputs.push(arg),
                _ if arg.starts_with('-') => return Err(format!("unknown option {arg}")),
                _ => options.inputs.push(arg),
            }
        }
        if options.inputs.is_empty() || options.inputs.iter().filter(|p| *p == "-").count() > 1 {
            return Err("provide inputs and use stdin at most once".into());
        }
        if options.threads == 0 || !matches!(options.format.as_str(), "json" | "md") {
            return Err("expected positive --threads and --format json or md".into());
        }
        if let Some(path) = file {
            if !config.brands.is_empty() {
                return Err("choose a brands file or CLI brands".into());
            }
            config = serde_json::from_slice(&fs::read(path).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        }
        if config.brands.is_empty() {
            return Err("provide at least one brand".into());
        }

        let mut aliases = Vec::new();
        for (i, brand) in config.brands.into_iter().enumerate() {
            if brand.name.is_empty() || options.names.contains(&brand.name) {
                return Err("expected nonempty, unique brand names".into());
            }
            options.names.push(brand.name);
            if !options.include_self {
                for domain in brand.owned_domains {
                    options
                        .excluded
                        .insert(normalize_host(&domain).ok_or("invalid owned domain")?);
                }
            }
            // Deduplicate before folding. Distinct spellings can match the same span.
            let mut seen = HashSet::new();
            for alias in brand.aliases {
                let bytes = alias.pattern.as_bytes();
                if bytes.is_empty() || !is_word(bytes[0]) || !is_word(bytes[bytes.len() - 1]) {
                    return Err(format!("invalid alias {:?}", alias.pattern));
                }
                if !seen.contains(&alias) {
                    aliases.push(Alias {
                        brand: i,
                        pattern: bytes.iter().copied().map(super::space).collect(),
                        case_sensitive: alias.case_sensitive,
                    });
                    seen.insert(alias);
                }
            }
        }
        if let Some(name) = config.focal_brand {
            options.focal = Some(
                options
                    .names
                    .iter()
                    .position(|n| n == &name)
                    .ok_or("unknown focal brand")?,
            );
        }
        Ok((options, aliases))
    }
}
