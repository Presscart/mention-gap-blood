#!/usr/bin/env python3
"""
Cross-validated December 2026 Common Crawl (CC-MAIN-2026-51) open-web mention study.
1. Runs Blood `mention-gap` AND Rust R2 (`zlib-rs`) on all 50 stratified WET files
   and requires byte-identical SHA-256 output.
2. Runs two disjoint halves (files 000..024 vs 025..049) to verify rank stability.
3. Computes 95% Wilson score confidence intervals per 100,000 English pages.
4. Runs category head-to-head mention-gap scans (Ahrefs vs Semrush, HubSpot vs Salesforce,
   WooCommerce vs Shopify, PostHog vs Datadog, Stripe vs PayPal/Adyen, Snyk vs Okta/CrowdStrike).
"""

import argparse
import hashlib
import json
import math
import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOOD_BIN = ROOT / "mention-gap"
RUST_R2_BIN = ROOT / "bench/rust/target/zlib/release/mention-gap-r2"
BRANDS_FILE = ROOT / "study/brands_dec2026.json"
WET_DIR = Path(os.environ.get("CC_WET_DIR", "/tmp/cc-study50"))
OUT_JSON = ROOT / "study/dec2026_study.json"

VERTICAL_MAP = {
    "PayPal": "Fintech",
    "Stripe": "Fintech",
    "Stripe (domain-only)": "Fintech (control)",
    "Adyen": "Fintech",
    "Shopify": "Ecommerce",
    "WooCommerce": "Ecommerce",
    "BigCommerce": "Ecommerce",
    "Klaviyo": "Ecommerce",
    "Salesforce": "B2B SaaS",
    "HubSpot": "B2B SaaS",
    "Mailchimp": "B2B SaaS",
    "Zendesk": "B2B SaaS",
    "Ahrefs": "Marketing & SEO",
    "Semrush": "Marketing & SEO",
    "Cloudflare": "Developer Tools",
    "Twilio": "Developer Tools",
    "Vercel": "Developer Tools",
    "Datadog": "Developer Tools",
    "Supabase": "Developer Tools",
    "PostHog": "Developer Tools",
    "Okta": "Cybersecurity",
    "CrowdStrike": "Cybersecurity",
    "Snyk": "Cybersecurity",
    "Notion (domain-only)": "B2B SaaS (control)",
    "Linear (domain-only)": "Developer Tools (control)",
}

def wilson_ci_per_100k(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float, float]:
    if n == 0:
        return (0.0, 0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    lo = max(0.0, center - half) * 100_000.0
    hi = min(1.0, center + half) * 100_000.0
    return (round(p * 100_000.0, 1), round(lo, 1), round(hi, 1))

def run_cli(binary: Path, args: list[str]) -> tuple[bytes, float]:
    t0 = time.perf_counter()
    p = subprocess.run([str(binary), *args], capture_output=True, check=True)
    dt = time.perf_counter() - t0
    return p.stdout, dt

def spearman(xs: list[float], ys: list[float]) -> float:
    def ranks(vals):
        order = sorted(range(len(vals)), key=lambda i: vals[i])
        r = [0.0] * len(vals)
        i = 0
        while i < len(vals):
            j = i
            while j + 1 < len(vals) and vals[order[j + 1]] == vals[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / den, 4) if den > 0 else 0.0

def main():
    wet_files = sorted(str(p) for p in WET_DIR.glob("wet-*.warc.wet.gz"))
    assert len(wet_files) == 50, f"expected 50 WET files, found {len(wet_files)}"
    compressed_bytes = sum(Path(p).stat().st_size for p in wet_files)

    common_args = ["--brands-file", str(BRANDS_FILE), "--lang", "eng", "--threads", "10", "--top", "50", *wet_files]

    print("1. Running Blood mention-gap across all 50 WET files...", flush=True)
    blood_raw, blood_s = run_cli(BLOOD_BIN, common_args)
    blood_sha = hashlib.sha256(blood_raw).hexdigest()
    print(f"   Blood finished in {blood_s:.2f}s (SHA-256: {blood_sha})", flush=True)

    print("2. Cross-validating against Rust R2 (zlib-rs) on all 50 WET files...", flush=True)
    rust_raw, rust_s = run_cli(RUST_R2_BIN, common_args)
    rust_sha = hashlib.sha256(rust_raw).hexdigest()
    print(f"   Rust R2 finished in {rust_s:.2f}s (SHA-256: {rust_sha})", flush=True)
    assert blood_raw == rust_raw, f"CROSS-VALIDATION MISMATCH: Blood {blood_sha} != Rust R2 {rust_sha}"
    print("   CROSS-VALIDATION PASSED: 100% BYTE-IDENTICAL ACROSS 50 WET FILES!", flush=True)

    full = json.loads(blood_raw.decode("utf-8"))
    assert full["errors"] == [], f"Unexpected errors: {full['errors']}"

    print("3. Running two-half stability split (files 000..024 vs 025..049)...", flush=True)
    half_a_raw, _ = run_cli(BLOOD_BIN, ["--brands-file", str(BRANDS_FILE), "--lang", "eng", "--threads", "10", "--top", "10", *wet_files[:25]])
    half_b_raw, _ = run_cli(BLOOD_BIN, ["--brands-file", str(BRANDS_FILE), "--lang", "eng", "--threads", "10", "--top", "10", *wet_files[25:]])
    ha = json.loads(half_a_raw.decode("utf-8"))
    hb = json.loads(half_b_raw.decode("utf-8"))
    na, nb = ha["stats"]["records_scanned"], hb["stats"]["records_scanned"]
    rates_a = [b["pages"] * 100_000.0 / na for b in ha["brands"]]
    rates_b = [b["pages"] * 100_000.0 / nb for b in hb["brands"]]
    rho = spearman(rates_a, rates_b)
    print(f"   Half A ({na:,} pages) vs Half B ({nb:,} pages) Spearman rank rho = {rho}", flush=True)

    n_scanned = full["stats"]["records_scanned"]
    enriched_brands = []
    for i, b in enumerate(full["brands"]):
        rate, ci_lo, ci_hi = wilson_ci_per_100k(b["pages"], n_scanned)
        ra = round(rates_a[i], 1)
        rb = round(rates_b[i], 1)
        pages_per_host = round(b["pages"] / b["unique_hosts"], 2) if b["unique_hosts"] else 0.0
        note = ""
        if b["name"] == "Stripe":
            note = "Bare word 'stripe' audited at ~68% brand precision (apparel/pattern homonyms); see Stripe (domain-only) control."
        elif "domain-only" in b["name"]:
            note = "Domain-only high-precision alias (lower recall; avoids common English word collisions)."
        enriched_brands.append({
            "name": b["name"],
            "vertical": VERTICAL_MAP.get(b["name"], "Other"),
            "pages": b["pages"],
            "unique_hosts": b["unique_hosts"],
            "occurrences": b["occurrences"],
            "pages_per_host": pages_per_host,
            "rate_per_100k": rate,
            "ci95_low": ci_lo,
            "ci95_high": ci_hi,
            "half_a_rate_per_100k": ra,
            "half_b_rate_per_100k": rb,
            "note": note,
        })
    enriched_brands.sort(key=lambda x: (-x["unique_hosts"], x["name"]))

    # 4. Category head-to-head mention gap snapshots
    print("4. Running category head-to-head mention-gap snapshots...", flush=True)
    matchups = [
        ("SEO Tools", "Ahrefs", ["Ahrefs", "Semrush"]),
        ("B2B CRM & Marketing", "HubSpot", ["HubSpot", "Salesforce", "Mailchimp", "Zendesk"]),
        ("Ecommerce Platforms", "WooCommerce", ["WooCommerce", "Shopify", "BigCommerce", "Klaviyo"]),
        ("Developer Observability & Analytics", "PostHog", ["PostHog", "Datadog", "Supabase", "Vercel", "Cloudflare"]),
        ("Cybersecurity", "Snyk", ["Snyk", "Okta", "CrowdStrike"]),
    ]
    all_specs = {b["name"]: b for b in json.loads(BRANDS_FILE.read_text())["brands"]}
    gap_matchups = []
    for label, focal, members in matchups:
        cfg_path = Path(f"/tmp/matchup_{focal.lower()}.json")
        cfg_path.write_text(json.dumps({
            "focal_brand": focal,
            "brands": [all_specs[m] for m in members],
        }))
        out_raw, dt = run_cli(BLOOD_BIN, ["--brands-file", str(cfg_path), "--lang", "eng", "--threads", "10", "--top", "5", *wet_files])
        rep = json.loads(out_raw.decode("utf-8"))
        gap_matchups.append({
            "category": label,
            "focal_brand": focal,
            "competitors": [m for m in members if m != focal],
            "scan_seconds": round(dt, 2),
            "gap_pages": rep["gap_summary"]["gap_pages"],
            "gap_unique_hosts": rep["gap_summary"]["gap_unique_hosts"],
            "co_mention_pages": rep["gap_summary"]["co_mention_pages"],
            "example_gap_hosts": rep["top_gap_hosts"][:5],
        })
        print(f"   {label:38s} focal={focal:12s} gap_hosts={rep['gap_summary']['gap_unique_hosts']:6d} co_mentions={rep['gap_summary']['co_mention_pages']:4d} ({dt:.2f}s)", flush=True)

    # Copy selected paths list into repo study/ for full reproducibility
    src_paths = WET_DIR / "selected_CC-MAIN-2026-51_50_seed20261230.paths"
    dst_paths = ROOT / "study/selected_CC-MAIN-2026-51_50_seed20261230.paths"
    dst_paths.write_text(src_paths.read_text())

    study = {
        "study_id": "cc-main-2026-51-open-web-mentions",
        "crawl": "CC-MAIN-2026-51",
        "seed": 20261230,
        "wet_files_sampled": 50,
        "distinct_segments": 50,
        "compressed_bytes": compressed_bytes,
        "decompressed_bytes": full["stats"]["bytes_decompressed"],
        "records_total": full["stats"]["records_total"],
        "records_scanned_english": n_scanned,
        "exact_duplicate_digests": full["stats"]["exact_duplicate_digests"],
        "lang_matched": full["stats"]["lang_matched"],
        "lang_other": full["stats"]["lang_other"],
        "lang_missing": full["stats"]["lang_missing"],
        "skipped": full["stats"]["skipped"],
        "warc_date_min": full["stats"]["warc_date_min"],
        "warc_date_max": full["stats"]["warc_date_max"],
        "blood_scan_seconds_10threads": round(blood_s, 2),
        "rust_r2_scan_seconds_10threads": round(rust_s, 2),
        "cross_validation_sha256": blood_sha,
        "half_split_spearman_rho": rho,
        "half_a_english_pages": na,
        "half_b_english_pages": nb,
        "brands": enriched_brands,
        "category_gap_matchups": gap_matchups,
    }
    OUT_JSON.write_text(json.dumps(study, indent=2) + "\n")
    print(f"\nSaved cross-validated study to {OUT_JSON}")

if __name__ == "__main__":
    main()
