#!/usr/bin/env python3
"""Standard-library mention-gap baseline."""

import argparse
import concurrent.futures
import contextlib
import gzip
import io
import json
import os
import re
import sys
import zlib

LIMIT = 8_388_608
BUFFER = 64 * 1024
SPACE = b" \t\n\r"
ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
WORD = re.compile(rb"[A-Za-z0-9_]")
SUFFIXES = (".md", ".txt", ".htm", ".html")
COUNTERS = ("files_processed", "bytes_decompressed", "records_total", "records_scanned",
            "exact_duplicate_digests", "lang_matched", "lang_other", "lang_missing")
SKIPS = ("warcinfo", "other_warc_type", "oversized_record", "bad_uri",
         "lang_filtered", "owned_domain")


def normalize_host(host):
    host = host.translate(ASCII_LOWER).removesuffix(".").removeprefix("www.")
    if (len(host) <= 253 and "." in host and ".." not in host
            and host[0] not in ".-" and host[-1] not in ".-"
            and re.fullmatch(r"[a-z0-9.-]+", host)):
        return host
    return None


def uri_host(uri):
    scheme, sep, rest = uri.partition("://")
    if not sep or scheme.translate(ASCII_LOWER) not in ("http", "https"):
        return None
    authority = re.split(r"[/#?]", rest, maxsplit=1)[0].rsplit("@", 1)[-1]
    if "[" in authority:
        return None
    return normalize_host(authority.partition(":")[0])


def sugar(spec):
    name, sep, rest = spec.partition("=")
    patterns = rest.split("|") if sep else [spec]
    owned = [p for p in patterns if "." in p and normalize_host(p)]
    return dict(name=name, aliases=[dict(pattern=p) for p in patterns], owned_domains=owned)


def compile_aliases(brand):
    # A single alternation would lose other terminal aliases at the same start.
    seen = set()
    for alias in brand["aliases"]:
        pattern = alias["pattern"].encode("utf-8")
        sensitive = alias.get("case_sensitive", False)
        if (not isinstance(sensitive, bool) or not WORD.match(pattern)
                or not WORD.match(pattern[-1:])):
            raise ValueError(f"invalid alias {pattern!r}")
        if (pattern, sensitive) in seen:
            continue
        seen.add((pattern, sensitive))
        body = b"".join(rb"[ \t\n\r]" if b in SPACE else re.escape(bytes([b]))
                        for b in pattern)
        yield re.compile(rb"(?<![A-Za-z0-9_])(?=(" + body + rb")(?![A-Za-z0-9_]))",
                         0 if sensitive else re.IGNORECASE)


class BrandSpec(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        specs = values.split(",") if option_string == "--competitors" else [values]
        for spec in specs:
            brand = sugar(spec)
            if option_string == "--brand" and namespace.focal_brand is None:
                namespace.focal_brand = brand["name"]
            namespace.brands.append(brand)


def number(text):
    if not re.fullmatch("[0-9]+", text) or int(text) > 2**64 - 1:
        raise argparse.ArgumentTypeError("expected an unsigned integer")
    return int(text)


def parse_args():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--brands-file")
    parser.set_defaults(brands=[], focal_brand=None)
    for option in ("--brand", "--competitor", "--competitors"):
        parser.add_argument(option, action=BrandSpec, metavar="SPEC")
    parser.add_argument("--exclude-domain", action="append", default=[])
    parser.add_argument("--include-self", action="store_true")
    parser.add_argument("--lang", default="any")
    parser.add_argument("--top", type=number, default=50)
    parser.add_argument("--min-competitors", type=number, default=1)
    parser.add_argument("--threads", type=number, default=1)
    parser.add_argument("--out-json")
    parser.add_argument("--out-md")
    parser.add_argument("--format", choices=("json", "md"), default="json")
    args = parser.parse_intermixed_args()
    if not args.threads or args.inputs.count("-") > 1:
        parser.error("expected positive --threads and stdin at most once")
    args.lang = args.lang.translate(ASCII_LOWER)
    try:
        if args.brands_file is not None:
            if args.brands:
                parser.error("choose a brands file or CLI brands")
            with open(args.brands_file, encoding="utf-8") as src:
                config = json.load(src)
            args.brands = config["brands"]
            args.focal_brand = config.get("focal_brand")
        args.names = [b["name"] for b in args.brands]
        if (not args.names or len(set(args.names)) != len(args.names)
                or any(not isinstance(n, str) or not n for n in args.names)):
            parser.error("expected nonempty, unique brand names")
        args.focal = (None if args.focal_brand is None
                      else args.names.index(args.focal_brand))
        domains = args.exclude_domain.copy()
        if not args.include_self:
            for brand in args.brands:
                domains.extend(brand.get("owned_domains", []))
        args.excluded = {normalize_host(d) for d in domains}
        if None in args.excluded:
            parser.error("invalid domain")
        args.regexes = [list(compile_aliases(b)) for b in args.brands]
    except (OSError, ValueError, AttributeError, KeyError, TypeError) as exc:
        parser.error(f"invalid configuration ({exc})")
    return args


def minimum(a, b):
    return min(a, b) if a and b else a or b


class Host:
    __slots__ = ("brands", "gap_pages", "sample")

    def __init__(self):
        self.brands = set()
        self.gap_pages = 0
        self.sample = ""


class Totals:
    def __init__(self, args):
        self.args = args
        self.stats = dict.fromkeys(COUNTERS, 0)
        self.stats.update(warc_date_min="", warc_date_max="", skipped=dict.fromkeys(SKIPS, 0))
        self.complete_bytes = 0
        self.digests = set()
        self.hosts = {}
        self.pages = [0] * len(args.names)
        self.occurrences = [0] * len(args.names)
        self.gap_pages = self.co_mentions = 0
        self.errors = []

    def scan(self, host, uri, payload):
        self.stats["records_scanned"] += 1
        matched = set()
        for i, regexes in enumerate(self.args.regexes):
            count = sum(1 for regex in regexes for _ in regex.finditer(payload))
            if count:
                self.pages[i] += 1
                self.occurrences[i] += count
                matched.add(i)
        if not matched:
            return
        entry = self.hosts.setdefault(host, Host())
        entry.brands.update(matched)
        focal = self.args.focal
        if focal is not None and focal not in matched:
            self.gap_pages += 1
            entry.gap_pages += 1
            entry.sample = minimum(entry.sample, uri)
        elif focal in matched and len(matched) > 1:
            self.co_mentions += 1

    def record(self, header, payload):
        stats, args = self.stats, self.args
        skip = stats["skipped"]
        stats["records_total"] += 1
        kind = header.get(b"warc-type", b"").lower()
        if payload is None:
            skip["oversized_record"] += 1
            return
        if kind != b"conversion":
            skip["warcinfo" if kind == b"warcinfo" else "other_warc_type"] += 1
            return
        uri = header.get(b"warc-target-uri", b"").decode("utf-8", "replace")
        host = uri_host(uri)
        if not host:
            skip["bad_uri"] += 1
            return
        lang = header.get(b"warc-identified-content-language", b"")
        if not lang:
            stats["lang_missing"] += 1
            if args.lang != "any":
                skip["lang_filtered"] += 1
                return
        elif args.lang == "any" or lang.partition(b",")[0].strip().lower() == args.lang.encode():
            stats["lang_matched"] += 1
        else:
            stats["lang_other"] += 1
            skip["lang_filtered"] += 1
            return
        if args.excluded and any(host == d or host.endswith("." + d) for d in args.excluded):
            skip["owned_domain"] += 1
            return
        date = header.get(b"warc-date", b"").decode("utf-8", "replace")
        stats["warc_date_min"] = minimum(stats["warc_date_min"], date)
        stats["warc_date_max"] = max(stats["warc_date_max"], date)
        digest = header.get(b"warc-block-digest")
        if digest:
            stats["exact_duplicate_digests"] += digest in self.digests
            self.digests.add(digest)
        self.scan(host, uri, payload)

    def merge(self, other):
        for key in COUNTERS:
            self.stats[key] += other.stats[key]
        for key in SKIPS:
            self.stats["skipped"][key] += other.stats["skipped"][key]
        for key, compare in (("warc_date_min", minimum), ("warc_date_max", max)):
            self.stats[key] = compare(self.stats[key], other.stats[key])
        self.stats["exact_duplicate_digests"] += len(self.digests.intersection(other.digests))
        self.digests.update(other.digests)
        for name, host in other.hosts.items():
            if name in self.hosts:
                entry = self.hosts[name]
                entry.brands.update(host.brands)
                entry.gap_pages += host.gap_pages
                entry.sample = minimum(entry.sample, host.sample)
            else:
                self.hosts[name] = host
        for i in range(len(self.pages)):
            self.pages[i] += other.pages[i]
            self.occurrences[i] += other.occurrences[i]
        self.gap_pages += other.gap_pages
        self.co_mentions += other.co_mentions
        self.errors.extend(other.errors)

    def report(self):
        args = self.args
        brands = [dict(name=name, pages=self.pages[i], unique_hosts=0,
                       occurrences=self.occurrences[i]) for i, name in enumerate(args.names)]
        gaps = dict(focal_brand=args.focal_brand, gap_pages=self.gap_pages,
                    gap_unique_hosts=0, co_mention_pages=self.co_mentions)
        hosts = []
        for name, host in self.hosts.items():
            for i in host.brands:
                brands[i]["unique_hosts"] += 1
            if args.focal is None or args.focal in host.brands:
                continue
            gaps["gap_unique_hosts"] += 1
            if len(host.brands) >= args.min_competitors:
                hosts.append(dict(host=name, competitor_count=len(host.brands),
                                  competitors=sorted(args.names[i] for i in host.brands),
                                  gap_pages=host.gap_pages, sample_url=host.sample))
        hosts.sort(key=lambda h: (-h["competitor_count"], -h["gap_pages"], h["host"]))
        return dict(schema_version=1, focal_brand=args.focal_brand, lang_filter=args.lang,
                    include_self=args.include_self, stats=self.stats, brands=brands,
                    gap_summary=gaps, top_gap_hosts=hosts[:args.top], errors=sorted(self.errors))


class Replay(io.RawIOBase):
    """Replay the magic bytes even if stdin is a pipe."""

    def __init__(self, prefix, stream):
        self.prefix = prefix
        self.stream = stream

    def readable(self):
        return True

    def readinto(self, target):
        if self.prefix:
            n = min(len(target), len(self.prefix))
            target[:n], self.prefix = self.prefix[:n], self.prefix[n:]
            return n
        return self.stream.readinto(target)


class CheckedGzipReader(gzip._GzipReader):
    """Keep CPython's streaming gzip and trailer checks, but validate every header.

    GzipFile skips reserved flag bits and discards FHCRC. Its internal reader
    provides the member boundary hook needed for concatenated input.
    """

    def _read_gzip_header(self):
        magic = self._fp.read(2)
        if not magic:
            return False
        if magic != b"\x1f\x8b":
            raise gzip.BadGzipFile("invalid member magic")

        crc = zlib.crc32(magic)

        def take(size):
            nonlocal crc
            chunk = self._fp.read(size)
            if len(chunk) != size:
                raise EOFError("truncated gzip header")
            crc = zlib.crc32(chunk, crc)
            return chunk

        header = take(8)
        method, flags = header[:2]
        if method != 8 or flags & 0xE0:
            raise gzip.BadGzipFile("invalid gzip header")
        self._last_mtime = int.from_bytes(header[2:6], "little")
        if flags & gzip.FEXTRA:
            take(int.from_bytes(take(2), "little"))
        for flag in (gzip.FNAME, gzip.FCOMMENT):
            if flags & flag:
                while take(1) != b"\0":
                    pass
        if flags & gzip.FHCRC:
            expected = (crc & 0xFFFF).to_bytes(2, "little")
            if take(2) != expected:
                raise gzip.BadGzipFile("invalid gzip header checksum")
        return True


class FramingError(Exception):
    pass


def frame(stream, totals):
    def line():
        raw = stream.readline()
        if not raw:
            return None
        totals.stats["bytes_decompressed"] += len(raw)
        if not raw.endswith(b"\n"):
            raise FramingError("truncated line")
        return raw[:-1].removesuffix(b"\r")

    def exact(n):
        data = stream.read(n)
        totals.stats["bytes_decompressed"] += len(data)
        if len(data) != n:
            raise FramingError("truncated record")
        return data

    version = line()
    while version == b"":
        version = line()
    while version is not None:
        if version not in (b"WARC/1.0", b"WARC/1.1"):
            raise FramingError("invalid version")
        header = {}
        while True:
            field = line()
            if field is None:
                raise FramingError("truncated header")
            if not field:
                break
            key, sep, value = field.partition(b":")
            if not sep or not key:
                raise FramingError("invalid header")
            key = key.lower()
            value = value.strip(b" \t")
            if key == b"content-length" and (key in header or not re.fullmatch(rb"[0-9]{1,12}", value)):
                raise FramingError("invalid content-length")
            header[key] = value
        if b"content-length" not in header:
            raise FramingError("invalid content-length")
        size = int(header[b"content-length"])
        if size > LIMIT:
            payload = None
            while size:
                n = min(BUFFER, size)
                exact(n)
                size -= n
        else:
            payload = exact(size)
        pair = exact(2)
        if pair != b"\n\n" and (pair != b"\r\n" or exact(2) != b"\r\n"):
            raise FramingError("invalid terminator")
        totals.record(header, payload)
        totals.complete_bytes = totals.stats["bytes_decompressed"]
        version = line()


def process(args, job):
    path, local = job
    totals = Totals(args)
    stats = totals.stats
    stats["files_processed"] = 1
    try:
        source = contextlib.nullcontext(sys.stdin.buffer) if path == "-" else open(path, "rb")
        with source as src:
            if local:
                size = os.fstat(src.fileno()).st_size
                stats["records_total"] = 1
                stats["bytes_decompressed"] = size
                if size > LIMIT:
                    stats["skipped"]["oversized_record"] = 1
                else:
                    stats["lang_missing"] = int(args.lang == "any")
                    totals.scan(path, path, src.read())
            else:
                prefix = src.read(2)
                with io.BufferedReader(Replay(prefix, src), BUFFER) as replay:
                    if prefix == b"\x1f\x8b":
                        with io.BufferedReader(CheckedGzipReader(replay), BUFFER) as gz:
                            frame(gz, totals)
                    else:
                        frame(replay, totals)
    except FramingError as exc:
        totals.errors.append(f"{path}: {exc}")
    except (gzip.BadGzipFile, EOFError, zlib.error):
        # A decoder may fail midway through a buffered read.
        stats["bytes_decompressed"] = totals.complete_bytes
        totals.errors.append(f"{path}: input or gzip error")
    except OSError:
        totals.errors.append(f"{path}: input error")
    return totals


def walk(path, errors):
    try:
        with os.scandir(path) as entries:
            for item in entries:
                if item.is_dir(follow_symlinks=False):
                    yield from walk(item.path, errors)
                elif (item.is_file(follow_symlinks=False)
                      and item.name.translate(ASCII_LOWER).endswith(SUFFIXES)):
                    yield item.path
    except OSError:
        errors.append(f"{path}: directory read error")


def jobs(args, errors):
    for path in args.inputs:
        if path != "-" and os.path.isdir(path):
            if not os.path.islink(path):
                for name in sorted(walk(path, errors)):
                    yield name, True
        else:
            yield path, False


def cell(text):
    return text.replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def markdown(report):
    stats, gaps = report["stats"], report["gap_summary"]
    lines = ["# Mention gap", "",
             f"Scanned {stats['records_scanned']} of {stats['records_total']} records. "
             f"Found {gaps['gap_pages']} gap pages, {gaps['gap_unique_hosts']} gap hosts, "
             f"and {gaps['co_mention_pages']} co-mention pages.", "",
             "| Brand | Pages | Unique hosts | Occurrences |", "| --- | ---: | ---: | ---: |"]
    lines += [f"| {cell(b['name'])} | {b['pages']} | {b['unique_hosts']} | {b['occurrences']} |"
              for b in report["brands"]]
    lines += ["", "## Top gap hosts", "", "| Host | Competitors | Gap pages | Sample URL |",
              "| --- | --- | ---: | --- |"]
    lines += [f"| {cell(h['host'])} | {cell(', '.join(h['competitors']))} | "
              f"{h['gap_pages']} | {cell(h['sample_url'])} |" for h in report["top_gap_hosts"]]
    if report["errors"]:
        lines += ["", "## Errors", *["- " + cell(e) for e in report["errors"]]]
    return "\n".join(lines) + "\n"


def main():
    args = parse_args()
    totals = Totals(args)
    work = jobs(args, totals.errors)
    if args.threads == 1:
        for job in work:
            totals.merge(process(args, job))
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.threads) as pool:
            for result in pool.map(lambda job: process(args, job), work):
                totals.merge(result)
    report = totals.report()
    output = json.dumps(report, separators=(",", ":"), ensure_ascii=False) + "\n"
    try:
        if args.out_json is not None:
            with open(args.out_json, "w", encoding="utf-8") as dest:
                dest.write(output)
        if args.out_md is not None:
            with open(args.out_md, "w", encoding="utf-8") as dest:
                dest.write(markdown(report))
        if args.out_json is None and args.out_md is None:
            text = output if args.format == "json" else markdown(report)
            sys.stdout.buffer.write(text.encode("utf-8"))
    except OSError as exc:
        print(exc, file=sys.stderr)
        return 1
    return int(bool(totals.errors))


if __name__ == "__main__":
    sys.exit(main())
