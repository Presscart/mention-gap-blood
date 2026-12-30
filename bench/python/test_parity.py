#!/usr/bin/env python3
"""Run after cargo build --release or cargo test --release in rust/."""

import gzip
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"
BRANDS = ["--brands-file", FIXTURES / "brands.json"]
SAMPLE = (FIXTURES / "sample.warc.wet").read_bytes()
EXPECTED = (FIXTURES / "expected.json").read_bytes()
MULTI = gzip.compress(SAMPLE[:137]) + gzip.compress(SAMPLE[137:])
PROGRAMS = [[ROOT / "rust" / "target" / "release" / f"mention-gap-r{i}"] for i in (1, 2)]
PROGRAMS.append([sys.executable, ROOT / "python" / "mention_gap.py"])


def record(host, payload, kind="conversion", lang="eng"):
    return (f"WARC/1.0\r\nWARC-Type: {kind}\r\nWARC-Target-URI: http://{host}\r\n"
            f"WARC-Identified-Content-Language: {lang}\r\n"
            f"Content-Length: {len(payload)}\r\n\r\n").encode() + payload + b"\r\n\r\n"


class Parity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def compare(self, *args, data=b"", status=0):
        outputs = []
        for command in PROGRAMS:
            proc = subprocess.run([*command, *args], input=data, capture_output=True)
            self.assertEqual(proc.returncode, status, (command, proc.stderr, proc.stdout))
            outputs.append(proc.stdout)
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])
        return outputs[0]

    def test_multi_member_and_stdin(self):
        path = self.root / "renamed.wet"
        path.write_bytes(MULTI)
        self.assertEqual(self.compare(*BRANDS, path), EXPECTED)
        for data in (MULTI, MULTI + bytes(19), SAMPLE):
            self.assertEqual(self.compare(*BRANDS, "-", data=data), EXPECTED)

    def test_parallel_merge(self):
        path = self.root / "not-gzip.gz"
        path.write_bytes(SAMPLE)
        one = self.compare(*BRANDS, path, "-", data=MULTI)
        many = self.compare(*BRANDS, path, "-", "--threads", "4", data=MULTI)
        self.assertEqual(one, many)
        report = json.loads(one)
        self.assertEqual(report["stats"]["exact_duplicate_digests"], 4)
        self.assertEqual(report["gap_summary"]["gap_unique_hosts"], 1)
        self.assertEqual(report["top_gap_hosts"][0]["gap_pages"], 4)

    def test_cli_filter_order_and_gap_threshold(self):
        args = ["--competitor", "Hatch", "--brand", "Stripe=stripe|stripe.com",
                "--competitors", "Analytics,Red Hat", "--lang", "ENG",
                "--exclude-domain", "WWW.SKIP.com.", "--min-competitors", "2", "-"]
        data = b"".join([record("x.com", b"", "warcinfo"), record("x.com", b"", "resource"),
                        record("[::1]", b""), record("stripe.com", b"", lang="fra"),
                        record("x.com", b"", lang=""), record("api.stripe.com", b"Hatch"),
                        record("a.skip.com", b"Analytics"), record("mystripe.com", b"Hatch")])
        report = json.loads(self.compare(*args, data=data))
        self.assertEqual(list(report["stats"]["skipped"].values()), [1, 1, 0, 1, 2, 2])
        self.assertEqual(report["gap_summary"]["gap_unique_hosts"], 1)
        self.assertEqual(report["top_gap_hosts"], [])
        report = json.loads(self.compare("--include-self", *args, data=data))
        self.assertEqual(report["stats"]["skipped"]["owned_domain"], 1)
        self.assertEqual(report["focal_brand"], "Stripe")

    def test_cross_file_gaps_sorting_and_limits(self):
        path = self.root / "first.wet"
        path.write_bytes(b"".join(record(host, b"Hatch") for host in
                                  ("z.com", "b.com", "a.com", "c.com", "d.com", "e.com")))
        second = b"".join([record("z.com", b"Stripe"), record("b.com", b"Red Hat"),
                           record("a.com", b"Red Hat"), record("c.com", b"Hatch"),
                           record("c.com", b"Red Hat")])
        args = [*BRANDS, path, "-", "--threads", "4"]
        out = json.loads(self.compare(*args, "--top", "3", data=second))
        self.assertEqual(out["gap_summary"]["gap_unique_hosts"], 5)
        self.assertEqual(out["gap_summary"]["gap_pages"], 10)
        self.assertEqual([h["host"] for h in out["top_gap_hosts"]], ["c.com", "a.com", "b.com"])
        limited = json.loads(self.compare(*args, "--top", "0", data=second))
        self.assertEqual(limited["gap_summary"], out["gap_summary"])
        self.assertFalse(limited["top_gap_hosts"])

    def test_no_focal_and_alias_identity(self):
        path = self.root / "config.json"
        path.write_text(json.dumps({"brands": [{"name": "Example", "aliases": [
            {"pattern": "Hatch"}, {"pattern": "Hatch"}, {"pattern": "hatch"},
            {"pattern": "Hatch", "case_sensitive": True}]}]}), encoding="utf-8")
        out = json.loads(self.compare("--brands-file", path, "-", data=record("a.com", b"Hatch hatch")))
        self.assertIsNone(out["focal_brand"])
        self.assertEqual(out["brands"][0]["occurrences"], 5)
        self.assertEqual(out["brands"][0]["pages"], 1)
        self.assertEqual(out["gap_summary"]["gap_pages"], 0)

    def test_normalize_once(self):
        data = record("stripe.com", b"Hatch") + record("www.www.stripe.com", b"Hatch")
        out = self.compare("--brand", "X=www.www.stripe.com", "--competitor", "Hatch",
                           "-", data=data)
        self.assertEqual(json.loads(out)["stats"]["skipped"]["owned_domain"], 1)

    def test_local_and_outputs(self):
        sub = self.root / "nested"
        sub.mkdir()
        (sub / "é.MD").write_text("Hatch", encoding="utf-8")
        (sub / "a.HTM").write_bytes(b"Stripe")
        (sub / "skip.js").write_bytes(b"Stripe")
        (self.root / "link.txt").symlink_to(sub / "a.HTM")
        (self.root / "again").symlink_to(sub)
        with (sub / "big.html").open("wb") as f:
            f.truncate(8_388_609)
        result = self.compare(*BRANDS, self.root, "--threads", "3")
        stats = json.loads(result)["stats"]
        self.assertEqual((stats["files_processed"], stats["lang_missing"]), (3, 2))
        self.assertEqual(stats["skipped"]["oversized_record"], 1)
        md = self.compare(*BRANDS, self.root, "--format", "md")
        j, m = self.root / "out.json", self.root / "summary.out"
        self.assertEqual(self.compare(*BRANDS, self.root, "--out-json", j, "--out-md", m), b"")
        self.assertEqual((j.read_bytes(), m.read_bytes()), (result, md))

    def test_gzip_header_integrity(self):
        member = gzip.compress(SAMPLE)
        header = bytearray(member[:10])
        header[3] = gzip.FHCRC | gzip.FNAME | gzip.FCOMMENT | gzip.FEXTRA
        header.extend(b"\x01\x00xname\0comment\0")
        header.extend((zlib.crc32(header) & 0xFFFF).to_bytes(2, "little"))
        self.assertEqual(self.compare(*BRANDS, "-", data=header + member[10:]), EXPECTED)
        header[-1] ^= 1
        self.compare(*BRANDS, "-", data=header + member[10:], status=1)
        reserved = member[:3] + b"\x20" + member[4:]
        self.compare(*BRANDS, "-", data=member + reserved, status=1)

    def test_corruption(self):
        bad = bytearray(MULTI)
        bad[-8] ^= 1
        for data in (gzip.compress(SAMPLE[:255])[:-2], MULTI[:-1], bytes(bad), MULTI + b"!", SAMPLE[:-1],
                     b"WARC/1.0\nContent-Length: 18446744073709551616\n\n"):
            with self.subTest(size=len(data)):
                output = self.compare(*BRANDS, "-", data=data, status=1)
                self.assertTrue(json.loads(output)["errors"])

    def test_reject_invalid_alias(self):
        for spec in ("X=", "X=!foo", "X=foo!"):
            self.assertEqual(self.compare("--brand", spec, "-", status=2), b"")


if __name__ == "__main__":
    unittest.main()
