# mention-gap v0.1 Canonical Specification

All implementations (Blood `mention-gap`, Rust `mention-gap-r1`, Rust `mention-gap-r2`, and Python `mention_gap.py`) MUST conform to this specification and emit **byte-identical canonical JSON** on identical inputs.

## 1. CLI Interface

```text
mention-gap [OPTIONS] <INPUT>...
```

Inputs (`<INPUT>...`):
- One or more paths to `.warc.wet.gz`, `.warc.wet`, local directories (recursively scanning `.md`, `.txt`, `.html`, `.htm` files sorted lexicographically by relative path; do not follow symlinks), or `-` for stdin.
- Gzip vs uncompressed detection MUST use the first two magic bytes (`0x1f 0x8b`), never the filename extension (so stdin and renamed files work identically).

Options:
- `--brands-file <PATH>`: JSON file defining tracked brands and optional focal brand:
  ```json
  {
    "focal_brand": "Stripe",
    "brands": [
      {
        "name": "Stripe",
        "aliases": [
          { "pattern": "stripe", "case_sensitive": false },
          { "pattern": "stripe.com", "case_sensitive": false }
        ],
        "owned_domains": ["stripe.com", "stripe.dev"]
      }
    ]
  }
  ```
- `--brand <SPEC>`: Sugar alternative to `--brands-file`. Format `Name=alias1|alias2` or `Name` (where `Name` is the sole alias). Repeatable; first `--brand` is the `focal_brand`.
- `--competitor <SPEC>`: Same format as `--brand`. Repeatable.
- `--competitors <CSV>`: Comma-separated list of competitor specs (e.g. `Shopify,HubSpot,Adyen`).
- `--exclude-domain <HOST>`: Repeatable extra domain to exclude (normalized, matched on DNS label boundary).
- `--include-self`: Do not exclude brand `owned_domains` (default: `false`).
- `--lang <CODE>`: Language filter for WET `WARC-Identified-Content-Language`. Default `any`. When set (e.g., `eng`), keep only records whose first comma-separated language code (trimmed, ASCII-lowercased) equals `<CODE>`.
- `--top <N>`: Maximum number of `top_gap_hosts` entries to emit (default `50`).
- `--min-competitors <N>`: Minimum distinct non-focal competitors required on a host to include it in `top_gap_hosts` (default `1`).
- `--threads <N>`: Worker threads for file-level parallelism (default `1` if unspecified, or explicit positive integer).
- `--out-json <PATH>`: Write canonical JSON to `<PATH>`.
- `--out-md <PATH>`: Write Markdown summary to `<PATH>`.
- `--format <json|md>`: Stdout format when `--out-json` / `--out-md` are not given (default `json`).

Auto-derived `owned_domains` for CLI sugar (`--brand` / `--competitor` / `--competitors`):
- If an alias contains `.`, contains no ASCII whitespace, and is a valid normalized host, auto-add it to that brand's `owned_domains`.

## 2. Pattern Validation & Token-Anchored Matching Semantics

- **Word byte**: `is_word(b)` is true iff `b` is in `A..=Z`, `a..=z`, `0..=9`, or `_`. All bytes `>= 0x80` are non-word (so `Stripe` matches `Stripe’s` with UTF-8 curly apostrophe `E2 80 99`).
- **Pattern edges**: Reject any alias that is empty or whose first or last byte is NOT `is_word(b)` (exit code 2). Interior punctuation (e.g. `stripe.com`, `AT&T`, `Google Analytics`) is allowed.
- **Whitespace class**: `0x20` (`' '`), `0x09` (`'\t'`), `0x0A` (`'\n'`), `0x0D` (`'\r'`) all fold to `0x20` (`' '`). Whitespace runs are NOT collapsed; NBSP is not treated as whitespace.
- **ASCII case folding**: For `case_sensitive: false`, bytes `A..=Z` fold to `a..=z`. For `case_sensitive: true`, bytes must match verbatim (except the whitespace class folding above).
- **Word boundaries**: A match of pattern `P` at payload byte range `[start, end)` is valid iff:
  - `start == 0 || !is_word(payload[start - 1])`
  - `end == payload.len() || !is_word(payload[end])`
- **Overlapping candidates**: Non-overlapping search with a boundary post-filter is FORBIDDEN because it drops matches (e.g. `Red Hat` + `Hatch` on `bored hatch`). All valid word-bounded matches MUST be detected.
- **Counting per record**:
  - Primary metric: presence per `(brand, record)`. Multiple aliases of the same brand on one record count as 1 page for that brand.
  - Secondary metric: `occurrences` counts every valid match position for each brand (if two aliases of the same brand match at the exact same `(start, end)` span, deduplicate identical `(pattern, case_sensitive)` aliases per brand during config load so R1 `aho-corasick` and R2 trie stay 100% identical, and count each distinct matching alias occurrence).
  - Gap definition (when `focal_brand` is present and at least 1 competitor exists):
    - A scanned record is a **gap page** if `focal_brand` is NOT matched on the record AND at least 1 non-focal brand IS matched on the record.
    - A scanned record is a **co-mention page** if `focal_brand` IS matched AND at least 1 non-focal brand IS matched.
    - A host is a **gap host** if `focal_brand` is NOT matched on ANY scanned record for that host AND at least `--min-competitors` distinct non-focal brands are matched across scanned records for that host.
    - `gap_unique_hosts` counts all hosts where `focal_brand` has 0 matched pages and at least 1 non-focal brand has >= 1 matched page (regardless of `--min-competitors` / `--top`, which only filter `top_gap_hosts`!).
    - On each gap host, `gap_pages` is the count of scanned records on that host mentioning at least 1 competitor (and not the focal brand, which is guaranteed since focal_brand has 0 pages on a gap host). `sample_url` is the lexicographically smallest URI (or file path in dir mode) among those gap pages on that host.

## 3. WARC WET Framing Rules

- **Version line**: Skip leading empty lines (`\r\n` or `\n`) only before a record header (at EOF, exit cleanly). Require version line starting with `WARC/1.0` or `WARC/1.1` (exact line after stripping trailing `\r\n` or `\n`).
- **Headers**: Read header lines until an empty line (`\r\n` or `\n`). Individual header lines are capped at `65_536` bytes (64 KiB; lines exceeding this cap fail with a framing error). Parse `Name: Value` (split on first `:`), ASCII-lowercase `Name`, trim ASCII spaces/tabs around `Value`.
  - Track: `warc-type`, `warc-target-uri`, `warc-date`, `warc-block-digest`, `warc-identified-content-language`, `content-length`.
- **Content-Length**: Required on every record. Must be 1..=12 ASCII digits (`0..=9`), parsed without overflow.
- **Payload**: Read exact `Content-Length` bytes.
  - Hard cap: `8_388_608` bytes (8 MiB). If `Content-Length > 8_388_608`, discard exact `Content-Length` bytes and increment `skipped.oversized_record` (do not scan payload, still verify terminator).
- **Record terminator**: After exact `Content-Length` bytes, require `\r\n\r\n` (or `\n\n` if bare LF). Next bytes must be `WARC/` or EOF. Any deviation, truncated payload, corrupt gzip, or trailing non-zero bytes after gzip EOF is a framing error: add to `errors[]` and exit with code `1`.
- **Record filtering order** (every record increments `records_total` by 1, and increments EITHER `records_scanned` OR exactly one `skipped.*` counter):
  1. If `Content-Length > 8_388_608` -> `skipped.oversized_record`
  2. Else if `warc-type` (lowercased) == `warcinfo` -> `skipped.warcinfo`
  3. Else if `warc-type` (lowercased) != `conversion` -> `skipped.other_warc_type`
  4. Else normalize host from `warc-target-uri`: if invalid -> `skipped.bad_uri`
  5. Else check language filter (`--lang`):
     - First update language counters on valid conversion records:
       - If `warc-identified-content-language` is empty/absent: `lang_missing += 1` (and if `--lang != any`, `skipped.lang_filtered += 1`, skip!)
       - Else extract primary code (substring before first `,`, trimmed, ASCII-lowercased):
         - If `--lang == any` or primary code == `--lang`: `lang_matched += 1`
         - Else: `lang_other += 1`, `skipped.lang_filtered += 1`, skip!
  6. Else check owned/excluded domain filter (unless `--include-self` is set for brand owned_domains; explicit `--exclude-domain` always applies):
     - Domain match on DNS label boundary: `host == dom || host.ends_with("." + dom)`.
     - If excluded -> `skipped.owned_domain += 1`, skip!
  7. Else -> `records_scanned += 1`:
     - Update `warc_date_min` / `warc_date_max` (lexicographic min/max over non-empty `warc-date`).
     - If `warc-block-digest` is non-empty: insert into digest set; if already seen, `exact_duplicate_digests += 1`.
     - Scan payload bytes with the matcher and update brand/host/gap stats.

## 4. Host Normalization

Given `WARC-Target-URI`:
1. Must start with `http://` or `https://` (ASCII case-insensitive).
2. Take authority substring up to first `/`, `?`, or `#` (or end of string).
3. If authority contains `@`, take substring after the last `@`.
4. Reject IPv6 bracket hosts (`[`) in v0.1 (`skipped.bad_uri`).
5. If authority contains `:`, take substring before the first `:`.
6. ASCII-lowercase.
7. Strip a single trailing `.` if present.
8. Strip leading `www.` if present (once).
9. Validate: length `1..=253`, contains at least one `.`, every byte in `[a-z0-9.-]`, no leading/trailing `.` or `-`, no `..`. Otherwise invalid (`skipped.bad_uri`).

## 5. Local Directory Mode

When an input path is a directory:
- Recursively walk all regular files (do not follow symlinks) whose ASCII-lowercased extension is `.md`, `.txt`, `.html`, or `.htm`.
- Sort file paths lexicographically (UTF-8 byte order).
- Each file counts as 1 record (`records_total += 1`, `bytes_decompressed += file_len`).
- If `file_len > 8_388_608` -> `skipped.oversized_record`.
- Otherwise `records_scanned += 1`, `lang_missing += 1` (if `--lang == any`), and the "host" and "url" are both the file's path string (local directory mode operates on files, not web hosts).

## 6. Canonical JSON Output

Emit compact or 2-space pretty JSON with exact key order below, UTF-8, trailing `\n`:
- Use **compact single-line JSON** (no extra whitespace, trailing `\n`) for `--out-json` / `--format json` so Blood, Rust `serde_json::to_string`, and Python `json.dumps(..., separators=(",", ":"))` match byte-for-byte!

Exact schema and key order:
```json
{
  "schema_version": 1,
  "focal_brand": "Stripe",
  "lang_filter": "any",
  "include_self": false,
  "stats": {
    "files_processed": 1,
    "bytes_decompressed": 181472319,
    "records_total": 45000,
    "records_scanned": 42000,
    "exact_duplicate_digests": 120,
    "lang_matched": 40500,
    "lang_other": 0,
    "lang_missing": 1500,
    "warc_date_min": "2026-12-01T07:49:00Z",
    "warc_date_max": "2026-12-01T10:48:55Z",
    "skipped": {
      "warcinfo": 1,
      "other_warc_type": 0,
      "oversized_record": 0,
      "bad_uri": 0,
      "lang_filtered": 0,
      "owned_domain": 45
    }
  },
  "brands": [
    {
      "name": "Stripe",
      "pages": 120,
      "unique_hosts": 95,
      "occurrences": 310
    }
  ],
  "gap_summary": {
    "focal_brand": "Stripe",
    "gap_pages": 400,
    "gap_unique_hosts": 320,
    "co_mention_pages": 35
  },
  "top_gap_hosts": [
    {
      "host": "example.com",
      "competitor_count": 3,
      "competitors": ["Adyen", "HubSpot", "Shopify"],
      "gap_pages": 4,
      "sample_url": "https://example.com/blog/payments-guide"
    }
  ],
  "errors": []
}
```

Sorting guarantees:
- `brands`: exact order given in config / CLI arguments.
- `top_gap_hosts`: sorted by `competitor_count DESC`, then `gap_pages DESC`, then `host ASC`, truncated to `--top N`.
- `top_gap_hosts[i].competitors`: sorted lexicographically ascending (`A`..`Z`).
- `top_gap_hosts[i].sample_url`: lexicographically smallest URI among gap pages on that host.
- `errors`: sorted lexicographically ascending.
- `warc_date_min` / `warc_date_max`: `""` if no scanned record had a `WARC-Date`.
- Note on `lang_matched` / `lang_missing` when `--lang any`:
  - If `warc-identified-content-language` is empty/absent: `lang_missing += 1` (and still scanned!).
  - If non-empty: `lang_matched += 1`.
  - Therefore when `--lang any`, `lang_matched + lang_missing == conversion records with valid URI`, and `lang_other == 0`.
