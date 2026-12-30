# Benchmarks

`mention-gap` in Blood against Rust and Python implementations of the same [specification](SPEC.md). Recorded 2026-12-30.

## Summary

**Where Blood wins**

- **One compressed WET file, against default Rust:** 1.46x to 1.56x faster than the three Rust builds using `flate2`'s default `miniz_oxide` backend.
- **The same file, same algorithm, faster Rust gzip:** 9% faster than the Rust trie with `zlib-rs`.
- **200 brands (223 aliases), uncompressed:** 2.0x faster than Rust `aho-corasick`. The Rust version of the same trie is only 5% behind Blood, so this win comes mainly from the algorithm, not the language.

**Where Rust wins**

- **One compressed WET file, best Rust build:** `aho-corasick` with `zlib-rs` had a 1% faster median than Blood. The ranges overlap, so we call it a near tie.
- **2 brands (2 aliases) and 25 brands (48 aliases), uncompressed:** Rust `aho-corasick` is about 1.6x and 1.3x faster.
- **10 files on 10 threads:** the `zlib-rs` builds have 13% (trie) and 27% (`aho-corasick`) higher throughput.
- **2,000 small local files:** every Rust build is faster, by 14% to 35% on one thread and 18% to 23% on 10 threads.

Blood's binary is the smallest of the native builds. Its peak memory is the highest of the native builds in four of the seven tests (1, 4, 5 and 7) and the lowest in one (6).

## Setup

| Item | Value |
| --- | --- |
| Machine | Apple M4 Max, 14 cores (10 performance), 36 GB RAM |
| OS | macOS arm64 (Darwin 25.6.0) |
| Blood | `blood 0.0.28` ([blood-lang.org](https://blood-lang.org)), `--release --opt 3 --lto thin` |
| Rust | `rustc 1.87.0 (17067e9ac 2025-05-09)`, `opt-level = 3`, `lto = "thin"`, `codegen-units = 1` |
| Python | Python 3.14.2 |
| Rust crates | `aho-corasick` 1.1.5, `flate2` 1.2.0, `miniz_oxide` 0.9.1, `zlib-rs` 0.6.10, `rayon` 1.12.0, `serde_json` 1.0.158 |

This Rust toolchain dates from May 2025. A newer one may give different results.

### Implementations

| Name | Matcher | Gzip | Binary (KiB) |
| --- | --- | --- | ---: |
| Blood | Trie, started at word starts | Blood standard library (pure Blood; `ffi` only for POSIX `fd` reads) | 747.8 |
| Rust R2 `zlib-rs` | Same trie design | `flate2` with `zlib-rs` | 858.3 |
| Rust R1 `zlib-rs` | `aho-corasick`, overlapping search | `flate2` with `zlib-rs` | 1059.3 |
| Rust R2 `miniz_oxide` | Same trie design | `flate2` default | 857.7 |
| Rust R2-checked | Same trie, overflow checks on | `flate2` default | 859.8 |
| Rust R1 `miniz_oxide` | `aho-corasick`, overlapping search | `flate2` default | 1058.6 |
| Python 3 | Standard library `re` | Standard library `gzip` | 19.0 (script) |

The Python version is a correctness check, not a tuned competitor.

### Parity gate

Implementations are only comparable if they do the same work, so all of them must produce byte-identical JSON for a workload. Every row in a workload has the same SHA-256.

| Workload | SHA-256 of the JSON output |
| --- | --- |
| 1 WET file, compressed, 25 brands (48 aliases) | `163c7ad514c0d46cddb9cb7163c2119804c7dd76c1b9fb8468625ee068339dd0` |
| 1 WET file, uncompressed, 25 brands (48 aliases) | `163c7ad514c0d46cddb9cb7163c2119804c7dd76c1b9fb8468625ee068339dd0` |
| 1 WET file, uncompressed, 2 brands (2 aliases) | `e54b7efa26fed5a86fa47a0f283887f59da634a43eab73b00961312597e0f0f1` |
| 1 WET file, uncompressed, 200 brands (223 aliases) | `e345640cdf794a7c1dbc564982118bd0509c218e97ea880a5429b5202a1581e8` |
| 10 WET files, compressed | `4fd818e7efb979889e816df571aee92a8e0607c84878987184407d70746fb388` |
| 2,000 local `.md` files, 1 and 10 threads | `1861371594e3eb8c3c1a360bf13e148eed486c7550c93980e24552cbc945d1a6` |
| 50-file study | `49a3a878d904df3748d8c3b754ef4b19e3eaff0df95c37af26378707bff061de` |

The compressed and uncompressed runs of the same file share a hash, as they should.

## Results

Times are wall-clock seconds. MB/s is decompressed data in decimal megabytes, based on the median. RSS is peak resident memory. **vs Blood** is that build's median divided by Blood's: above 1.00x means Blood was faster.

### 1. One compressed WET file, 1 thread

67,596,569 bytes compressed, 181,472,319 decompressed. 22,400 records, 9,686 scanned.

| Implementation | Runs | Median | Min | Max | MB/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R1 `zlib-rs` | 7 | 0.439017 | 0.431861 | 0.469549 | 413.36 | 7.11 | 0.99x |
| **Blood** | 7 | 0.445439 | 0.442002 | 0.481038 | 407.4 | 7.28 | 1.00x |
| Rust R2 `zlib-rs` | 7 | 0.484705 | 0.478691 | 0.506069 | 374.4 | 5.39 | 1.09x |
| Rust R1 `miniz_oxide` | 7 | 0.651702 | 0.628954 | 0.699677 | 278.46 | 7.09 | 1.46x |
| Rust R2 `miniz_oxide` | 7 | 0.690136 | 0.682185 | 0.698029 | 262.95 | 5.58 | 1.55x |
| Rust R2-checked | 7 | 0.696913 | 0.691965 | 0.699318 | 260.39 | 5.55 | 1.56x |
| Python 3 | 2 | 33.039129 | 32.990389 | 33.087869 | 5.49 | 26.13 | 74.17x |

### 2. The same file uncompressed, 25 brands (48 aliases), 1 thread

| Implementation | Runs | Median | Min | Max | MB/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R1 `miniz_oxide` | 7 | 0.119798 | 0.11928 | 0.120834 | 1514.82 | 6.41 | 0.76x |
| Rust R1 `zlib-rs` | 7 | 0.121355 | 0.119665 | 0.148209 | 1495.38 | 7.03 | 0.77x |
| **Blood** | 7 | 0.156951 | 0.155431 | 0.160417 | 1156.24 | 6.53 | 1.00x |
| Rust R2-checked | 7 | 0.168572 | 0.166012 | 0.175049 | 1076.53 | 5.39 | 1.07x |
| Rust R2 `zlib-rs` | 7 | 0.168661 | 0.167152 | 0.179651 | 1075.96 | 5.25 | 1.07x |
| Rust R2 `miniz_oxide` | 7 | 0.17575 | 0.17092 | 0.188656 | 1032.56 | 5.38 | 1.12x |
| Python 3 | 2 | 31.937465 | 31.895446 | 31.979485 | 5.68 | 24.12 | 203.49x |

The gzip backend is not used here. Differences between the `zlib-rs` and `miniz_oxide` rows show how much two builds of the same code can vary.

### 3. The same file uncompressed, 2 brands (2 aliases), 1 thread

9,691 records scanned.

| Implementation | Runs | Median | Min | Max | MB/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R1 `miniz_oxide` | 5 | 0.085378 | 0.084011 | 0.086821 | 2125.53 | 6.2 | 0.63x |
| Rust R1 `zlib-rs` | 5 | 0.086445 | 0.085611 | 0.087395 | 2099.29 | 6.64 | 0.64x |
| **Blood** | 5 | 0.134796 | 0.133902 | 0.136599 | 1346.28 | 5.98 | 1.00x |
| Rust R2 `zlib-rs` | 5 | 0.141387 | 0.141185 | 0.142578 | 1283.52 | 4.73 | 1.05x |
| Rust R2-checked | 5 | 0.14187 | 0.141557 | 0.144388 | 1279.15 | 4.78 | 1.05x |
| Rust R2 `miniz_oxide` | 5 | 0.143866 | 0.142474 | 0.150778 | 1261.4 | 4.83 | 1.07x |

### 4. The same file uncompressed, 200 brands (223 aliases), 1 thread

9,686 records scanned.

| Implementation | Runs | Median | Min | Max | MB/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Blood** | 5 | 0.186612 | 0.183427 | 0.206386 | 972.46 | 9.17 | 1.00x |
| Rust R2 `zlib-rs` | 5 | 0.195971 | 0.193094 | 0.204827 | 926.02 | 7.67 | 1.05x |
| Rust R2 `miniz_oxide` | 5 | 0.199533 | 0.193237 | 0.200943 | 909.48 | 8.02 | 1.07x |
| Rust R2-checked | 5 | 0.200948 | 0.194969 | 0.204519 | 903.08 | 7.8 | 1.08x |
| Rust R1 `miniz_oxide` | 5 | 0.366625 | 0.35999 | 0.387888 | 494.98 | 7.98 | 1.96x |
| Rust R1 `zlib-rs` | 5 | 0.37247 | 0.359811 | 0.382018 | 487.21 | 8.09 | 2.00x |

### 5. Ten compressed WET files, 10 threads

677,802,630 bytes compressed, 1,854,907,080 decompressed. 222,292 records, 96,428 scanned.

| Implementation | Runs | Median | Min | Max | MB/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R1 `zlib-rs` | 5 | 0.550624 | 0.516757 | 0.630664 | 3368.73 | 56.84 | 0.79x |
| Rust R2 `zlib-rs` | 5 | 0.620428 | 0.602477 | 0.75429 | 2989.72 | 48.91 | 0.89x |
| **Blood** | 5 | 0.698043 | 0.63737 | 0.859917 | 2657.29 | 66.19 | 1.00x |
| Rust R1 `miniz_oxide` | 5 | 0.759582 | 0.736773 | 0.89838 | 2442.01 | 55.16 | 1.09x |
| Rust R2-checked | 5 | 0.815196 | 0.791997 | 0.875263 | 2275.41 | 49.66 | 1.17x |
| Rust R2 `miniz_oxide` | 5 | 0.873497 | 0.815785 | 0.897969 | 2123.54 | 50.3 | 1.25x |

This is the noisiest workload. Rust R1 `zlib-rs` is clearly ahead: its slowest run beat Blood's fastest. The Blood and R2 `zlib-rs` ranges overlap.

### 6. 2,000 local `.md` files, 1 thread

11,232,850 bytes in total.

| Implementation | Runs | Median | Min | Max | Pages/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R1 `zlib-rs` | 7 | 0.049086 | 0.047735 | 0.050035 | 40745.2 | 3.91 | 0.74x |
| Rust R1 `miniz_oxide` | 7 | 0.049826 | 0.047997 | 0.051606 | 40140.0 | 3.64 | 0.75x |
| Rust R2 `miniz_oxide` | 7 | 0.057683 | 0.057046 | 0.06924 | 34672.3 | 3.59 | 0.87x |
| Rust R2 `zlib-rs` | 7 | 0.058018 | 0.05712 | 0.05908 | 34472.0 | 3.42 | 0.88x |
| Rust R2-checked | 7 | 0.058152 | 0.057129 | 0.059416 | 34392.8 | 3.56 | 0.88x |
| **Blood** | 7 | 0.06619 | 0.064751 | 0.073156 | 30216.0 | 3.25 | 1.00x |
| Python 3 | 3 | 5.855201 | 5.812377 | 5.872063 | 341.6 | 22.61 | 88.46x |

### 7. 2,000 local `.md` files, 10 threads

| Implementation | Runs | Median | Min | Max | Pages/s | RSS (MiB) | vs Blood |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Rust R2-checked | 7 | 0.021019 | 0.020257 | 0.021486 | 95149.7 | 4.89 | 0.81x |
| Rust R1 `zlib-rs` | 7 | 0.021072 | 0.020641 | 0.021807 | 94910.6 | 5.5 | 0.81x |
| Rust R2 `zlib-rs` | 7 | 0.021257 | 0.020435 | 0.023832 | 94084.4 | 4.77 | 0.82x |
| Rust R2 `miniz_oxide` | 7 | 0.021944 | 0.021127 | 0.023451 | 91141.3 | 4.97 | 0.85x |
| Rust R1 `miniz_oxide` | 7 | 0.021997 | 0.020507 | 0.022541 | 90922.5 | 5.36 | 0.85x |
| **Blood** | 7 | 0.025954 | 0.025694 | 0.026318 | 77060.2 | 7.06 | 1.00x |
| Python 3 | 3 | 5.992416 | 5.91336 | 6.621186 | 333.8 | 28.14 | 230.89x |

### Study run: 50 compressed WET files, 10 threads

3,523,762,706 bytes compressed, 9,700,583,815 decompressed (9.70 GB). 1,152,789 records, 519,101 English pages scanned.

| Implementation | Runs | Seconds |
| --- | ---: | ---: |
| **Blood** | 1 | 3.73 |
| Rust R2 `zlib-rs` | 1 | 4.32 |

Treat this as a correctness check at scale more than a speed result. It is one run each, with Blood always first, and it leaves out Rust R1 `zlib-rs`, the fastest build in the 10-file test. That test, with repeated runs, favors Rust.

## Why the results look like this

We have not profiled these runs. The measurements narrow down the causes, but the explanations below are our reading of the code and data.

- **Gzip decides the compressed result.** Changing only the backend from `miniz_oxide` to `zlib-rs` takes the Rust trie from 0.690136 s to 0.484705 s. Blood's lead over default Rust is therefore mostly a faster decompressor, and a Rust user can get most of it back with one feature flag.
- **Pattern count decides the matcher result.** From 2 aliases (2 brands) to 48 aliases (25 brands) to 223 aliases (200 brands), Rust `aho-corasick` with `zlib-rs` goes from 2099.29 to 1495.38 to 487.21 MB/s. Blood goes from 1346.28 to 1156.24 to 972.46 MB/s.
- **Why the trie holds up.** Both tries read every byte to find word starts, but only look up a pattern at a word start. Most words fail within a few bytes, however many patterns are loaded.
- **Why `aho-corasick` slows down.** With few patterns, it can use SIMD prefilters to skip text. With many patterns and an overlapping search, that advantage goes away. The crate also picks its automaton type automatically, and may choose a slower, more compact one for large sets. We used the default and did not test forcing a DFA.
- **Overlapping search is required.** The specification counts every valid match, so R1 cannot use the crate's faster non-overlapping modes. R1 also copies each page containing tabs or line breaks to normalize whitespace first. A better-tuned R1 may be possible.
- **Why small files cost Blood more.** Blood creates and merges a separate set of result maps for every file. That is cheap for a large WET file and expensive for a small Markdown page. It may also contribute to the higher memory use in the 10-file batch.

## Reproducing

Run everything from the repository root.

### Build

Install Blood (`curl -fsSL https://blood-lang.org/install.sh | sh`) and build all binaries:

```sh
blood build --release --opt 3 --lto thin -o mention-gap

(
  cd bench/rust
  cargo build --release
  cargo build --profile release-checked
  cargo build --release --features zlib-backend --target-dir target/zlib
)
```

### Study hash

This repeats the 50-file run. The output should have SHA-256 `49a3a878d904df3748d8c3b754ef4b19e3eaff0df95c37af26378707bff061de` from both programs.

```sh
scripts/fetch_cc_sample.sh 50 20261230 ./cc-sample/study50

for bin in ./mention-gap bench/rust/target/zlib/release/mention-gap-r2; do
  "$bin" --brands-file study/brands_dec2026.json --lang eng --threads 10 --top 50 \
    cc-sample/study50/wet-*.warc.wet.gz | shasum -a 256
done
```

### Timing harness

`bench/run_bench.py` checks parity across all programs before timing, then checks every timed run again. It takes one R1 and one R2 per invocation, so run it once per gzip backend:

```sh
python3 bench/run_bench.py \
  --blood ./mention-gap \
  --r1 bench/rust/target/release/mention-gap-r1 \
  --r2 bench/rust/target/release/mention-gap-r2 \
  --r2-checked bench/rust/target/release-checked/mention-gap-r2 \
  --python bench/python/mention_gap.py \
  --brands-file study/brands_dec2026.json \
  --lang eng \
  --inputs cc-sample/study50/wet-000.warc.wet.gz \
  --threads 1 --runs 7 --out-dir bench/results/repro-miniz

python3 bench/run_bench.py \
  --blood ./mention-gap \
  --r1 bench/rust/target/zlib/release/mention-gap-r1 \
  --r2 bench/rust/target/zlib/release/mention-gap-r2 \
  --python bench/python/mention_gap.py \
  --brands-file study/brands_dec2026.json \
  --lang eng \
  --inputs cc-sample/study50/wet-000.warc.wet.gz \
  --threads 1 --runs 7 --out-dir bench/results/repro-zlib
```

For the uncompressed test, run `gunzip -c` on `crawl-data/CC-MAIN-2026-51/segments/1796106874220.62/wet/CC-MAIN-20261201074856-20261201104856-00000.warc.wet.gz` and pass the result to `--inputs` with `--brands-file bench/fixtures/brands_2.json`, `study/brands_dec2026.json`, or `bench/fixtures/brands_200.json`. For the 10-file batch test, pass `wet-000.warc.wet.gz` through `wet-009.warc.wet.gz` from `study/selected_CC-MAIN-2026-51_50_seed20261230.paths` with `--threads 10 --lang eng`. For the local folder test, extract the first 2,000 English `conversion` records (201 to 49,999 bytes) from that same first WET file as `.md` files and pass the folder with `--lang any`.

### Reproducibility notes

- **Binary sizes in `m4max_bench.json`:** `binary_kb` in `m4max_bench.json` uses binary KiB (`bytes / 1024`: 747.8 KiB for Blood = 765,752 bytes). `bench/run_bench.py` reports decimal KB (`bytes / 1000`).
- **Local folder hashes depend on the path you pass,** because file paths appear in the report.
- **This is one laptop.** We have no Linux or x86 results.

Raw results: [`bench/results/m4max_bench.json`](bench/results/m4max_bench.json) and [`study/dec2026_study.json`](study/dec2026_study.json). The ratios and percentages above are calculated from those files.
