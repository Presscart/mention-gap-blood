mod config;
mod wet;

pub use config::Alias;
use config::Config;
use rayon::prelude::*;
use serde::Serialize;
use std::{
    collections::{HashMap, HashSet},
    fmt::Write as _,
    fs,
    io::{self, Write},
    path::Path,
    process::ExitCode,
};

const MAX_RECORD: u64 = 8_388_608;

#[inline]
pub fn is_word(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

#[inline]
pub fn space(b: u8) -> u8 {
    match b {
        b'\t' | b'\n' | b'\r' => b' ',
        _ => b,
    }
}

pub trait Matcher: Sync {
    fn build(aliases: Vec<Alias>) -> Result<Self, String>
    where
        Self: Sized;
    fn count(&self, payload: &[u8], counts: &mut [u64]);
}

fn normalize_host(raw: &str) -> Option<String> {
    let lower = raw.to_ascii_lowercase();
    let host = lower.strip_suffix('.').unwrap_or(&lower);
    let host = host.strip_prefix("www.").unwrap_or(host);
    (host.len() <= 253
        && host.contains('.')
        && !host.contains("..")
        && !host.starts_with(['.', '-'])
        && !host.ends_with(['.', '-'])
        && host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'.' | b'-')))
    .then(|| host.to_owned())
}

fn uri_host(uri: &str) -> Option<String> {
    let (scheme, rest) = uri.split_once("://")?;
    if !scheme.eq_ignore_ascii_case("http") && !scheme.eq_ignore_ascii_case("https") {
        return None;
    }
    let authority = rest.split(['/', '?', '#']).next()?.rsplit('@').next()?;
    if authority.contains('[') {
        return None;
    }
    normalize_host(authority.split(':').next()?)
}

#[derive(Default, Serialize)]
struct Skipped {
    warcinfo: u64,
    other_warc_type: u64,
    oversized_record: u64,
    bad_uri: u64,
    lang_filtered: u64,
    owned_domain: u64,
}

#[derive(Default, Serialize)]
struct Stats {
    files_processed: u64,
    bytes_decompressed: u64,
    records_total: u64,
    records_scanned: u64,
    exact_duplicate_digests: u64,
    lang_matched: u64,
    lang_other: u64,
    lang_missing: u64,
    warc_date_min: String,
    warc_date_max: String,
    skipped: Skipped,
}

fn update_min(min: &mut String, value: &str) {
    if !value.is_empty() && (min.is_empty() || value < min.as_str()) {
        min.clear();
        min.push_str(value);
    }
}

impl Stats {
    fn dates(&mut self, low: &str, high: &str) {
        update_min(&mut self.warc_date_min, low);
        if high > self.warc_date_max.as_str() {
            self.warc_date_max = high.to_owned();
        }
    }

    fn merge(&mut self, other: Self) {
        self.files_processed += other.files_processed;
        self.bytes_decompressed += other.bytes_decompressed;
        self.records_total += other.records_total;
        self.records_scanned += other.records_scanned;
        self.exact_duplicate_digests += other.exact_duplicate_digests;
        self.lang_matched += other.lang_matched;
        self.lang_other += other.lang_other;
        self.lang_missing += other.lang_missing;
        self.dates(&other.warc_date_min, &other.warc_date_max);
        self.skipped.warcinfo += other.skipped.warcinfo;
        self.skipped.other_warc_type += other.skipped.other_warc_type;
        self.skipped.oversized_record += other.skipped.oversized_record;
        self.skipped.bad_uri += other.skipped.bad_uri;
        self.skipped.lang_filtered += other.skipped.lang_filtered;
        self.skipped.owned_domain += other.skipped.owned_domain;
    }
}

#[derive(Serialize)]
struct BrandResult {
    name: String,
    pages: u64,
    unique_hosts: u64,
    occurrences: u64,
}

#[derive(Serialize)]
struct GapSummary {
    focal_brand: Option<String>,
    gap_pages: u64,
    gap_unique_hosts: u64,
    co_mention_pages: u64,
}

#[derive(Serialize)]
struct GapHost {
    host: String,
    competitor_count: usize,
    competitors: Vec<String>,
    gap_pages: u64,
    sample_url: String,
}

#[derive(Serialize)]
struct Report {
    schema_version: u8,
    focal_brand: Option<String>,
    lang_filter: String,
    include_self: bool,
    stats: Stats,
    brands: Vec<BrandResult>,
    gap_summary: GapSummary,
    top_gap_hosts: Vec<GapHost>,
    errors: Vec<String>,
}

#[derive(Default)]
struct Host {
    brands: HashSet<usize>,
    gap_pages: u64,
    sample: String,
}

#[derive(Default)]
struct Totals {
    stats: Stats,
    digests: HashSet<Vec<u8>>,
    hosts: HashMap<String, Host>,
    pages: Vec<u64>,
    occurrences: Vec<u64>,
    counts: Vec<u64>,
    gap_pages: u64,
    co_mentions: u64,
    errors: Vec<String>,
}

impl Totals {
    fn new(config: &Config) -> Self {
        let zeros = vec![0; config.names.len()];
        Self {
            pages: zeros.clone(),
            occurrences: zeros.clone(),
            counts: zeros,
            ..Self::default()
        }
    }

    fn digest(&mut self, digest: Vec<u8>) {
        if !digest.is_empty() && !self.digests.insert(digest) {
            self.stats.exact_duplicate_digests += 1;
        }
    }

    fn scan(
        &mut self,
        config: &Config,
        matcher: &impl Matcher,
        host: String,
        url: &str,
        payload: &[u8],
    ) {
        self.stats.records_scanned += 1;
        self.counts.fill(0);
        matcher.count(payload, &mut self.counts);
        if !self.counts.iter().any(|&n| n != 0) {
            return;
        }
        let entry = self.hosts.entry(host).or_default();
        let mut competitor = false;
        for (i, &count) in self.counts.iter().enumerate() {
            if count > 0 {
                self.pages[i] += 1;
                self.occurrences[i] += count;
                entry.brands.insert(i);
                competitor |= Some(i) != config.focal;
            }
        }
        if competitor {
            if let Some(focal) = config.focal {
                if self.counts[focal] == 0 {
                    self.gap_pages += 1;
                    entry.gap_pages += 1;
                    update_min(&mut entry.sample, url);
                } else {
                    self.co_mentions += 1;
                }
            }
        }
    }

    fn merge(mut self, other: Self) -> Self {
        self.stats.merge(other.stats);
        for digest in other.digests {
            self.digest(digest);
        }
        for (name, host) in other.hosts {
            match self.hosts.entry(name) {
                std::collections::hash_map::Entry::Vacant(v) => {
                    v.insert(host);
                }
                std::collections::hash_map::Entry::Occupied(mut o) => {
                    let entry = o.get_mut();
                    entry.brands.extend(host.brands);
                    entry.gap_pages += host.gap_pages;
                    update_min(&mut entry.sample, &host.sample);
                }
            }
        }
        for i in 0..self.pages.len() {
            self.pages[i] += other.pages[i];
            self.occurrences[i] += other.occurrences[i];
        }
        self.gap_pages += other.gap_pages;
        self.co_mentions += other.co_mentions;
        self.errors.extend(other.errors);
        self
    }

    fn report(mut self, config: &Config) -> Report {
        let focal_brand = config.focal.map(|i| config.names[i].clone());
        let mut gap_summary = GapSummary {
            focal_brand: focal_brand.clone(),
            gap_pages: self.gap_pages,
            gap_unique_hosts: 0,
            co_mention_pages: self.co_mentions,
        };
        let mut brands: Vec<_> = config
            .names
            .iter()
            .enumerate()
            .map(|(i, name)| BrandResult {
                name: name.clone(),
                pages: self.pages[i],
                unique_hosts: 0,
                occurrences: self.occurrences[i],
            })
            .collect();
        let mut top_gap_hosts = Vec::new();
        for (host, state) in self.hosts {
            for &i in &state.brands {
                brands[i].unique_hosts += 1;
            }
            if config.focal.is_some_and(|i| !state.brands.contains(&i)) {
                gap_summary.gap_unique_hosts += 1;
                if state.brands.len() >= config.min_competitors {
                    let mut competitors: Vec<_> = state
                        .brands
                        .iter()
                        .map(|&i| config.names[i].clone())
                        .collect();
                    competitors.sort_unstable();
                    top_gap_hosts.push(GapHost {
                        host,
                        competitor_count: competitors.len(),
                        competitors,
                        gap_pages: state.gap_pages,
                        sample_url: state.sample,
                    });
                }
            }
        }
        top_gap_hosts.sort_unstable_by(|a, b| {
            b.competitor_count
                .cmp(&a.competitor_count)
                .then(b.gap_pages.cmp(&a.gap_pages))
                .then(a.host.cmp(&b.host))
        });
        top_gap_hosts.truncate(config.top);
        self.errors.sort_unstable();
        Report {
            schema_version: 1,
            focal_brand,
            lang_filter: config.lang.clone(),
            include_self: config.include_self,
            stats: self.stats,
            brands,
            gap_summary,
            top_gap_hosts,
            errors: self.errors,
        }
    }
}

enum Job {
    Wet(String),
    Local(String),
}

fn walk(path: &Path, files: &mut Vec<String>, errors: &mut Vec<String>) {
    let fail = || format!("{}: directory read error", path.display());
    let Ok(entries) = fs::read_dir(path) else {
        errors.push(fail());
        return;
    };
    for entry in entries {
        let Ok(entry) = entry else {
            errors.push(fail());
            continue;
        };
        let Ok(kind) = entry.file_type() else {
            errors.push(fail());
            continue;
        };
        let child = entry.path();
        if kind.is_dir() {
            walk(&child, files, errors);
        } else if kind.is_file() {
            if let Some(name) = child.to_str() {
                if [".md", ".txt", ".html", ".htm"].iter().any(|s| {
                    name.get(name.len().saturating_sub(s.len())..)
                        .is_some_and(|ext| ext.eq_ignore_ascii_case(s))
                }) {
                    files.push(name.to_owned());
                }
            }
        }
    }
}

fn local_file(
    path: &str,
    config: &Config,
    matcher: &impl Matcher,
    totals: &mut Totals,
) -> io::Result<()> {
    let len = fs::metadata(path)?.len();
    totals.stats.bytes_decompressed += len;
    totals.stats.records_total += 1;
    if len > MAX_RECORD {
        totals.stats.skipped.oversized_record += 1;
    } else {
        let payload = fs::read(path)?;
        totals.stats.lang_missing += u64::from(config.lang == "any");
        totals.scan(config, matcher, path.to_owned(), path, &payload);
    }
    Ok(())
}

fn run(config: &Config, matcher: &impl Matcher) -> Result<Report, String> {
    let mut jobs = Vec::new();
    let mut errors = Vec::new();
    for path in &config.inputs {
        let p = Path::new(path);
        if path != "-" && p.is_dir() {
            if p.is_symlink() {
                continue;
            }
            let mut paths = Vec::new();
            walk(p, &mut paths, &mut errors);
            paths.sort_unstable();
            jobs.extend(paths.into_iter().map(Job::Local));
        } else {
            jobs.push(Job::Wet(path.clone()));
        }
    }
    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(config.threads)
        .build()
        .map_err(|e| e.to_string())?;
    let mut totals = pool
        .install(|| {
            jobs.par_iter()
                .map(|job| {
                    let mut file = Totals::new(config);
                    match job {
                        Job::Local(path) => {
                            if local_file(path, config, matcher, &mut file).is_err() {
                                file.errors.push(format!("{path}: input error"));
                            }
                        }
                        Job::Wet(path) => {
                            if let Err(e) = wet::process(path, config, matcher, &mut file) {
                                file.errors.push(format!("{path}: {e}"));
                            }
                        }
                    }
                    file.stats.files_processed = 1;
                    file
                })
                .reduce_with(Totals::merge)
        })
        .unwrap_or_else(|| Totals::new(config));
    totals.errors.extend(errors);
    Ok(totals.report(config))
}

fn cell(s: &str) -> String {
    s.replace('|', "\\|").replace(['\r', '\n'], " ")
}

impl Report {
    fn markdown(&self) -> String {
        let mut out = format!(
            "# Mention gap\n\nScanned {} of {} records. Found {} gap pages, {} gap hosts, and {} co-mention pages.\n\n",
            self.stats.records_scanned,
            self.stats.records_total,
            self.gap_summary.gap_pages,
            self.gap_summary.gap_unique_hosts,
            self.gap_summary.co_mention_pages
        );
        out.push_str(
            "| Brand | Pages | Unique hosts | Occurrences |\n| --- | ---: | ---: | ---: |\n",
        );
        for b in &self.brands {
            writeln!(
                out,
                "| {} | {} | {} | {} |",
                cell(&b.name),
                b.pages,
                b.unique_hosts,
                b.occurrences
            )
            .unwrap();
        }
        out.push_str("\n## Top gap hosts\n\n| Host | Competitors | Gap pages | Sample URL |\n| --- | --- | ---: | --- |\n");
        for h in &self.top_gap_hosts {
            writeln!(
                out,
                "| {} | {} | {} | {} |",
                cell(&h.host),
                cell(&h.competitors.join(", ")),
                h.gap_pages,
                cell(&h.sample_url)
            )
            .unwrap();
        }
        if !self.errors.is_empty() {
            out.push_str("\n## Errors\n\n");
            for e in &self.errors {
                writeln!(out, "- {}", cell(e)).unwrap();
            }
        }
        out
    }

    fn json(&self) -> io::Result<String> {
        let mut text = serde_json::to_string(self)?;
        text.push('\n');
        Ok(text)
    }

    fn emit(&self, config: &Config) -> io::Result<()> {
        if let Some(path) = &config.out_json {
            fs::write(path, self.json()?)?;
        }
        if let Some(path) = &config.out_md {
            fs::write(path, self.markdown())?;
        }
        if config.out_json.is_none() && config.out_md.is_none() {
            let text = if config.format == "md" {
                self.markdown()
            } else {
                self.json()?
            };
            io::stdout().lock().write_all(text.as_bytes())?;
        }
        Ok(())
    }
}

pub fn main_for<M: Matcher>() -> ExitCode {
    if std::env::args().nth(1).as_deref() == Some("--help") {
        println!(
            "Usage: [--brands-file PATH | --brand SPEC ...] [--competitor SPEC] [--competitors CSV]
       [--exclude-domain HOST] [--include-self] [--lang CODE] [--top N]
       [--min-competitors N] [--threads N] [--out-json PATH] [--out-md PATH]
       [--format json|md] INPUT..."
        );
        return ExitCode::SUCCESS;
    }
    let parsed = Config::parse(std::env::args().skip(1))
        .and_then(|(config, aliases)| M::build(aliases).map(|matcher| (config, matcher)));
    let (config, matcher) = match parsed {
        Ok(args) => args,
        Err(e) => {
            eprintln!("{e}");
            return ExitCode::from(2);
        }
    };
    match run(&config, &matcher).and_then(|report| {
        report.emit(&config).map_err(|e| e.to_string())?;
        Ok(report.errors.is_empty())
    }) {
        Ok(true) => ExitCode::SUCCESS,
        Ok(false) => ExitCode::FAILURE,
        Err(e) => {
            eprintln!("{e}");
            ExitCode::FAILURE
        }
    }
}
