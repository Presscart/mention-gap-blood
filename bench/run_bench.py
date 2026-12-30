#!/usr/bin/env python3
"""Gate all implementations and thread counts before timing any workload."""

import argparse
import csv
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import time


def positive(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return value


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("blood", "r1", "r2", "r2-checked", "python", "brands-file", "out-dir"):
        parser.add_argument("--" + option, required=option != "r2-checked", type=Path)
    parser.add_argument("--inputs", nargs="+", required=True,
                        help="paths processed together as one workload")
    parser.add_argument("--per-input", action="store_true",
                        help="benchmark each input separately")
    parser.add_argument("--threads", nargs="+", default=["1"],
                        help="positive counts separated by spaces or commas")
    parser.add_argument("--lang", default="any",
                        help="language filter passed through to all implementations")
    parser.add_argument("--runs", type=positive, default=5)
    args = parser.parse_args()
    try:
        args.threads = list(dict.fromkeys(positive(n) for arg in args.threads for n in arg.split(",")))
    except (ValueError, argparse.ArgumentTypeError):
        parser.error("invalid --threads list")
    return args


@dataclass
class Case:
    name: str
    path: Path
    threads: int
    inputs: list
    command: list

    def label(self):
        return f"{self.name} with {self.threads} thread(s) on {', '.join(self.inputs)}"


def cases(programs, inputs, brands, threads, lang="any"):
    for count in threads:
        for name, path in programs.items():
            cmd = [str(path.absolute())]
            if name == "Python":
                cmd.insert(0, sys.executable)
            cmd.extend(["--brands-file", str(brands), "--lang", lang, "--threads", str(count), *inputs])
            yield Case(name, path, count, inputs, cmd)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def invoke(case, timed=False):
    command = case.command
    if timed:
        command = ["/usr/bin/time", "-l" if sys.platform == "darwin" else "-v", *command]
    env = dict(os.environ, LC_ALL="C")
    start = time.perf_counter_ns()
    proc = subprocess.run(command, capture_output=True, env=env, stdin=subprocess.DEVNULL)
    elapsed = (time.perf_counter_ns() - start) / 1e9
    if proc.returncode:
        message = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"{case.label()} exited {proc.returncode}\n{message}")
    return proc.stdout, elapsed, proc.stderr


def rss_mib(stderr, platform):
    if platform == "darwin":
        match = re.search(rb"(?m)^\s*(\d+)\s+maximum resident set size\s*$", stderr)
        divisor = 1024**2
    else:
        match = re.search(rb"Maximum resident set size \(kbytes\):\s*(\d+)", stderr)
        divisor = 1024
    if not match:
        raise RuntimeError("could not read peak RSS from /usr/bin/time")
    return int(match[1]) / divisor


def verify(case, data, expected, digest):
    observed = sha(data)
    if observed != digest or data != expected:
        offset = next((i for i, (a, b) in enumerate(zip(data, expected)) if a != b),
                      min(len(data), len(expected)))
        raise RuntimeError(f"parity failure for {case.label()} at byte {offset}\n"
                           f"expected SHA-256 {digest}\nreceived SHA-256 {observed}")


def parity_gate(group):
    expected = None
    for case in group:
        data, _, _ = invoke(case)
        if expected is None:
            expected, digest = data, sha(data)
        else:
            verify(case, data, expected, digest)
    report = json.loads(expected.decode("utf-8"))
    canonical = (json.dumps(report, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    if (expected != canonical or report.get("schema_version") != 1 or report.get("errors") != []
            or not all(isinstance(report.get("stats", {}).get(k), int)
                       for k in ("bytes_decompressed", "records_scanned"))):
        raise RuntimeError("expected a successful compact mention-gap v1 report with a final LF")
    print(f"Parity passed for {len(group)} configurations. SHA-256 {digest}", file=sys.stderr)
    return expected, digest, report["stats"]


def input_sizes(inputs):
    compressed = on_disk = 0
    for name in inputs:
        path = Path(name)
        if path.is_dir():
            if path.is_symlink():
                continue
            for root, _, files in os.walk(path, followlinks=False):
                for filename in files:
                    item = Path(root) / filename
                    if (filename.lower().endswith((".md", ".txt", ".htm", ".html"))
                            and not item.is_symlink() and item.is_file()):
                        on_disk += item.stat().st_size
        elif path.is_file():
            size = path.stat().st_size
            on_disk += size
            with path.open("rb") as src:
                if src.read(2) == b"\x1f\x8b":
                    compressed += size
        else:
            raise ValueError(f"benchmarks require repeatable files or directories, got {name}")
    return compressed, on_disk


def summarize(case, samples, sizes, digest, stats):
    seconds = [s["wall_s"] for s in samples]
    median = statistics.median(seconds)
    compressed, on_disk = sizes
    size = case.path.stat().st_size
    return dict(
        workload=", ".join(case.inputs), implementation=case.name, threads=case.threads,
        runs=len(samples), sha256=digest, median_s=median, min_s=min(seconds), max_s=max(seconds),
        input_bytes=on_disk, compressed_bytes=compressed,
        bytes_decompressed=stats["bytes_decompressed"], records_scanned=stats["records_scanned"],
        input_mb_s=on_disk / 1e6 / median,
        compressed_mb_s=compressed / 1e6 / median if compressed else None,
        uncompressed_mb_s=stats["bytes_decompressed"] / 1e6 / median,
        pages_s=stats["records_scanned"] / median,
        peak_rss_mib=max(s["rss_mib"] for s in samples),
        binary_bytes=size, binary_kb=size / 1000, binary_mb=size / 1e6,
        command=case.command, samples=samples,
    )


def benchmark(programs, workloads, brands, threads, runs, lang="any"):
    gated = []
    for inputs in workloads:
        sizes = input_sizes(inputs)
        group = list(cases(programs, inputs, brands, threads, lang))
        gated.append((group, sizes, parity_gate(group)))

    rows = []
    for group, sizes, (expected, digest, stats) in gated:
        samples = [[] for _ in group]
        for run in range(runs):
            # Rotate the first program to reduce systematic warm-cache effects.
            for index in range(len(group)):
                i = (index + run) % len(group)
                case = group[i]
                data, elapsed, stderr = invoke(case, timed=True)
                verify(case, data, expected, digest)
                samples[i].append(dict(wall_s=elapsed, rss_mib=rss_mib(stderr, sys.platform)))
        rows.extend(summarize(case, sample, sizes, digest, stats)
                    for case, sample in zip(group, samples))
    return rows


def markdown(rows):
    lines = [
        "# Mention gap benchmarks", "",
        "Each configuration passed byte parity before timing. Every timed run matched its reference.",
        "Wall time includes process startup and the time wrapper. Rates use the median wall time.",
        "MB and KB use decimal units. Peak RSS is the largest measured value in MiB.",
        "Python size covers the script. Native sizes cover the executable.",
        "Gzip throughput counts compressed files only. Decoded throughput includes all inputs.",
        "Pages/s counts scanned records.", "",
    ]
    last = None
    for row in rows:
        if row["workload"] != last:
            if last is not None:
                lines.append("")
            last = row["workload"]
            title = last.replace("\n", " ").replace("\r", " ")
            lines += [f"## {title}", "", f"SHA-256 `{row['sha256']}`", "",
                      "| Implementation | Threads | Runs | Median s | Min s | Max s | Gzip MB/s | Decoded MB/s | Pages/s | Peak RSS MiB | Size KB |",
                      "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        gzip_rate = row["compressed_mb_s"]
        compressed = "n/a" if gzip_rate is None else f"{gzip_rate:.2f}"
        lines.append(f"| {row['implementation']} | {row['threads']} | {row['runs']} | "
                     f"{row['median_s']:.6f} | {row['min_s']:.6f} | {row['max_s']:.6f} | "
                     f"{compressed} | {row['uncompressed_mb_s']:.2f} | {row['pages_s']:.1f} | "
                     f"{row['peak_rss_mib']:.2f} | {row['binary_kb']:.2f} |")
    return "\n".join(lines) + "\n"


def write_reports(out_dir, rows):
    out_dir.mkdir(parents=True, exist_ok=True)
    fields = [key for key in rows[0] if key not in ("command", "samples")]
    with (out_dir / "bench_results.csv").open("w", newline="", encoding="utf-8") as dest:
        writer = csv.DictWriter(dest, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    (out_dir / "bench_results.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "BENCHMARKS.md").write_text(markdown(rows), encoding="utf-8")


def main():
    args = parse_args()
    programs = {"Blood": args.blood, "R1": args.r1, "R2": args.r2}
    if args.r2_checked:
        programs["R2 checked"] = args.r2_checked
    programs["Python"] = args.python
    workloads = [[path] for path in args.inputs] if args.per_input else [args.inputs]
    try:
        rows = benchmark(programs, workloads, args.brands_file, args.threads, args.runs, args.lang)
        write_reports(args.out_dir, rows)
    except (OSError, RuntimeError, ValueError) as exc:
        sys.exit(f"Benchmark aborted. {exc}")
    print(f"Wrote {len(rows)} results to {args.out_dir}")


if __name__ == "__main__":
    main()
