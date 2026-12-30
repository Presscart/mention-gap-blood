# Launch copy

## Show HN

**Title**

```text
Show HN: Mention-gap, a Common Crawl brand mention scanner written in Blood
```

**URL**

```text
https://github.com/Presscart/mention-gap-blood
```

**First comment**

```text
Hi HN, I'm the founder of Presscart. mention-gap scans Common Crawl WET files (or a folder of saved .md/.txt/.html pages) and lists the sites that mention your competitors but never mention you.

We wrote it in Blood v0.0.28 because we wanted to try the language on a real job: multi-member gzip, WARC framing, multi-pattern matching, hash maps and threads. To keep ourselves honest, we also wrote Rust and Python versions of the same spec and required byte-identical JSON from all of them before comparing times.

Results on an M4 Max (Blood v0.0.28 vs Rust 1.87.0; note Rust 1.87.0 is from May 2025, and `std.compress.gzip` in Blood is pure Blood stdlib):

- One compressed WET file (25 brands / 48 aliases), one thread: Blood took 0.445s. Rust with flate2's default miniz_oxide took 0.652s to 0.697s. Switching Rust to zlib-rs brought it to 0.439s with aho-corasick and 0.485s with the same trie we use in Blood. So Blood beats the Rust defaults, and roughly ties the best Rust build.

- 200 brands (223 aliases), uncompressed: Blood ran at 972 MB/s and Rust aho-corasick at 487 MB/s. The same trie in Rust ran at 926 MB/s, so that win is mostly the algorithm.

- 2 brands (2 aliases) and 25 brands (48 aliases), uncompressed: Rust aho-corasick wins clearly, 2,099 vs 1,346 MB/s and 1,495 vs 1,156 MB/s.

- 10 files on 10 threads: Rust with zlib-rs wins, 2,990 to 3,369 MB/s vs 2,657 MB/s.

- 2,000 small local files on 10 threads: Rust wins again, about 94,000 vs 77,000 pages/s for the same trie.

We then scanned 50 WET files from the December 2026 crawl (CC-MAIN-2026-51): 1.15M records, of which 519,101 were English pages. Blood and Rust produced the same SHA-256 on all 9.70 GB of decompressed text.

Two things we learned from the data:

- Brand rankings were very stable between two halves of the sample (Spearman rho = 0.9946). The rates were not: PayPal appeared on 4,479 pages per 100k in one half and 6,253 in the other. I would trust the order more than the exact numbers.

- Exact matching has limits. In a 25-snippet manual audit of English hits, "Stripe" was the payments company only 17/25 (~68%) of the time, because stripes are also a pattern on clothes. Counting only "stripe.com" drops it from 3,904 pages to 94, so neither number is quite right. Similarly, PayPal (5.4%) and Shopify (4.6%) reflect checkout badges and storefront footers as much as editorial mentions.

Other limitations: HTML is scanned as raw bytes in v0.1, WET files have no JavaScript-rendered content, and 75% of top US/UK news sites block CCBot (per BuzzStream). A static crawl also cannot tell you what AI Assistants (ChatGPT, Claude, Perplexity, Gemini) recommend today, or what Google AI surfaces (Google AI Mode, AI Overviews) recommend today. Presscart offers a free daily tracker ($0/mo, 5 unbranded prompts daily on ChatGPT and Google AI Mode) for that side, and this open-source tool works completely standalone without it.

Code, benchmarks and caveats: https://github.com/Presscart/mention-gap-blood
Study: https://www.presscart.com/ai-index

I'd especially like feedback on the aho-corasick baseline. If we configured it badly, I'd like to fix it and rerun.
```

## X thread

**1/7**

```text
We wrote a Common Crawl brand mention scanner in Blood (blood-lang v0.0.28).

One M4 Max thread gets through 407 MB/s of decompressed text, from a 748 KiB binary.

It beat Rust on some tests and lost on others. All published:
https://github.com/Presscart/mention-gap-blood
```

**2/7** (attach chart 1)

```text
One compressed WET file, one thread, median of 7 runs:

Rust aho-corasick + zlib-rs: 0.439s
Blood: 0.445s
Rust trie + zlib-rs: 0.485s
Rust with default gzip: 0.652s to 0.690s

Blood beats the Rust defaults and roughly ties the best Rust build.
```

**3/7** (attach chart 2)

```text
Uncompressed, the winner depends on how many aliases you search for.

2 brands (2 aliases): Rust aho-corasick 2,099 MB/s, Blood 1,346
25 brands (48 aliases): Rust 1,495, Blood 1,156
200 brands (223 aliases): Blood 972, Rust 487

Our trie ported to Rust hits 926 at 200. That win is mostly the algorithm.
```

**4/7** (attach chart 3)

```text
Where Rust clearly won:

10 WET files, 10 threads, zlib-rs:
Rust 2,990 to 3,369 MB/s, Blood 2,657

2,000 small Markdown files, 10 threads, same trie:
Rust 94,084 pages/s, Blood 77,060
```

**5/7**

```text
None of this counts unless the programs do the same work, so every version had to produce byte-identical JSON.

On 50 WET files (9.70 GB decompressed), Blood and Rust both gave SHA-256 49a3a878...
```

**6/7** (attach chart 4)

```text
We used it on the December 2026 crawl: 1,152,789 records, 519,101 English pages.

Brand ranks held across two halves of the sample (rho = 0.9946).

But "stripe" was the brand only ~68% of the time. Shirts have stripes too.

https://www.presscart.com/ai-index
```

**7/7**

```text
Common Crawl is step 1: who the open web mentions.

Step 2 is what buyers are told today, which no static crawl can show:

AI Assistants: ChatGPT, Claude, Perplexity, Gemini
Google AI surfaces: Google AI Mode, AI Overviews

Track 5 unbranded prompts daily on ChatGPT and Google AI Mode free ($0/mo) at https://www.presscart.com
```

## Charts

Label every chart "Apple M4 Max, median wall time, byte-identical output" and start every axis at zero.

**Chart 1: one compressed WET file, 1 thread (seconds, lower is better)**

| Build | Seconds |
| --- | ---: |
| Rust `aho-corasick` + `zlib-rs` | 0.439 |
| Blood | 0.445 |
| Rust trie + `zlib-rs` | 0.485 |
| Rust `aho-corasick` + `miniz_oxide` | 0.652 |
| Rust trie + `miniz_oxide` | 0.690 |

**Chart 2: brand/alias scaling, uncompressed, 1 thread (MB/s, higher is better)**

| Set | Blood trie | Rust trie | Rust `aho-corasick` |
| --- | ---: | ---: | ---: |
| 2 brands (2 aliases) | 1,346 | 1,284 | 2,099 |
| 25 brands (48 aliases) | 1,156 | 1,076 | 1,495 |
| 200 brands (223 aliases) | 972 | 926 | 487 |

Rust figures are from the `zlib-rs` builds.

**Chart 3: where Rust wins, 10 threads (higher is better, two panels)**

| Workload | Blood | Rust trie + `zlib-rs` | Rust `aho-corasick` + `zlib-rs` |
| --- | ---: | ---: | ---: |
| 10 WET files (MB/s) | 2,657 | 2,990 | 3,369 |
| 2,000 `.md` files (pages/s) | 77,060 | 94,084 | 94,911 |

**Chart 4: pages per 100k English pages, `CC-MAIN-2026-51`**

Use "Common Crawl, 519,101 English pages" as the label here instead of the benchmark label.

| Brand | Pages per 100k |
| --- | ---: |
| PayPal | 5,383.7 |
| Shopify | 4,602.2 |
| Stripe (~68% precision) | 752.1 |
| WooCommerce | 429.4 |
| Salesforce | 318.0 |
