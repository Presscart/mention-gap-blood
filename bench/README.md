# Mention gap baselines

R1 uses Aho-Corasick with overlapping matches. R2 starts a flat 256-way trie at each ASCII word start. Both binaries link the same Rust library for configuration, WET parsing, aggregation and serialization. Python uses one compiled bytes lookahead per distinct alias, including aliases that share a starting position.

## Build and verify

Run these commands from the repository root with Cargo and CPython. The Python implementation uses only the standard library. It extends CPython's internal `gzip._GzipReader` to validate the optional header checksum and reserved bits for every member. The suite was tested with CPython 3.14.

```sh
cd rust
cargo build --release
cargo test --release
cargo build --profile release-checked
cargo test --profile release-checked
cargo build --release --features zlib-backend --target-dir target/zlib
cargo test --release --features zlib-backend --target-dir target/zlib
cd ..
python3 python/test_parity.py
python3 -m unittest test_bench
```

The ordinary release uses miniz_oxide. The checked profile enables integer overflow checks. The separate target directory keeps zlib-rs builds available alongside the default binaries.

The Rust and Python tests compress the same fixture into two gzip members split inside a record. They compare the exact output bytes to `fixtures/expected.json`. The fixture is small enough for a smoke test. Use representative inputs for throughput measurements.

## Scan

```sh
rust/target/release/mention-gap-r1 --brands-file fixtures/brands.json fixtures/sample.warc.wet
rust/target/release/mention-gap-r2 --brand 'Stripe=stripe|stripe.com' --competitors 'Hatch,Red Hat' fixtures/sample.warc.wet
python3 python/mention_gap.py --brands-file fixtures/brands.json --format md fixtures/sample.warc.wet
```

See [SPEC.md](SPEC.md) for the CLI and counting rules. Without a focal brand, both focal fields are JSON null and gap counters are zero. Local files count individually in `files_processed` and keep the input directory prefix in their host and URL. A WET language filter leaves local files eligible. For a gzip decoder failure, the report counts decompressed bytes through the last fully framed record. Configuration errors exit with status 2. Input errors exit with status 1.

## Benchmark

Set `BLOOD` to the external Blood mention-gap executable. The following command checks the pipeline on the fixture.

```sh
python3 run_bench.py \
  --blood "$BLOOD" \
  --r1 rust/target/release/mention-gap-r1 \
  --r2 rust/target/release/mention-gap-r2 \
  --r2-checked rust/target/release-checked/mention-gap-r2 \
  --python python/mention_gap.py \
  --brands-file fixtures/brands.json \
  --inputs fixtures/sample.warc.wet \
  --threads 1 4 --runs 5 --out-dir results
```

By default all inputs form one workload so workers can process multiple WET files concurrently. Add `--per-input` for separate measurements of a compressed file, its decoded copy and a local directory. Keep the output directory outside any input directory to avoid scanning previous Markdown reports.

Every implementation at every requested thread count must emit the same compact JSON bytes for a workload. The harness compares the SHA-256 digest and the bytes before any timing, then checks every timed run again. It writes `bench_results.csv`, `bench_results.json` and `BENCHMARKS.md` only after all runs pass. The JSON includes individual samples and commands.

Wall time includes process startup and the timing wrapper. Rates use the median wall time and decimal MB. Gzip throughput counts compressed input bytes only, and is absent for plain workloads. Decoded throughput uses `bytes_decompressed` and pages/s uses `records_scanned`. Peak RSS is the largest measured value in MiB, from `/usr/bin/time -l` on macOS or GNU time on Linux. File size uses decimal KB and MB and covers the executable or Python script.
