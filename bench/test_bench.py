"""Exercise the harness without requiring an external Blood installation."""

import csv
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_bench as bench

ROOT = Path(__file__).resolve().parent
BRANDS = ROOT / "fixtures" / "brands.json"
SAMPLE = ROOT / "fixtures" / "sample.warc.wet"
PROGRAMS = {
    "R1": ROOT / "rust" / "target" / "release" / "mention-gap-r1",
    "R2": ROOT / "rust" / "target" / "release" / "mention-gap-r2",
    "Python": ROOT / "python" / "mention_gap.py",
}


class Harness(unittest.TestCase):
    def test_one_byte_difference_aborts_before_any_timing(self):
        expected = (ROOT / "fixtures" / "expected.json").read_bytes()
        changed = expected[:-1] + b" "
        calls = []

        def invoke(case, timed=False):
            calls.append(timed)
            data = changed if len(calls) == 12 else expected
            return data, 1, b""

        with patch.object(bench, "invoke", invoke):
            with self.assertRaisesRegex(RuntimeError, "parity failure"):
                bench.benchmark(PROGRAMS, [[str(SAMPLE)]] * 2, BRANDS, [1, 4], 1)
        self.assertEqual(calls, [False] * 12)

    def test_rss_units(self):
        self.assertEqual(bench.rss_mib(b"    2097152  maximum resident set size\n", "darwin"), 2)
        self.assertEqual(bench.rss_mib(b"Maximum resident set size (kbytes): 2048\n", "linux"), 2)

    def test_measure_and_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local = root / "dir"
            local.mkdir()
            (local / "nested.MD").write_bytes(b"Hatch")
            (local / "ignore.py").write_bytes(b"ignored")
            packed = root / "renamed"
            packed.write_bytes(gzip.compress(SAMPLE.read_bytes()))
            workloads = [[str(packed)], [str(SAMPLE), str(local)]]
            rows = bench.benchmark(PROGRAMS, workloads, BRANDS, [1, 2], 2)
            self.assertEqual(len(rows), 12)
            for row in rows:
                self.assertGreater(row["peak_rss_mib"], 0)
                self.assertLessEqual(row["min_s"], row["median_s"])
                self.assertLessEqual(row["median_s"], row["max_s"])
                self.assertEqual(len(row["samples"]), 2)
                self.assertEqual(row["pages_s"], row["records_scanned"] / row["median_s"])
            self.assertEqual(rows[0]["compressed_bytes"], packed.stat().st_size)
            self.assertEqual(rows[-1]["input_bytes"], SAMPLE.stat().st_size + 5)
            self.assertIsNone(rows[-1]["compressed_mb_s"])
            bench.write_reports(root, rows)
            self.assertEqual(json.loads((root / "bench_results.json").read_text()), rows)
            with (root / "bench_results.csv").open() as src:
                self.assertEqual(len(list(csv.DictReader(src))), len(rows))
            report = (root / "BENCHMARKS.md").read_text()
            self.assertIn(rows[0]["sha256"], report)
            self.assertNotIn("\u2014", report)


if __name__ == "__main__":
    unittest.main()
