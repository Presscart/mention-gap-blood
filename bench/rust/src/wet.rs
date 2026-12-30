use super::{Config, MAX_RECORD, Matcher, Totals, uri_host};
use flate2::{bufread::GzDecoder, read::MultiGzDecoder};
use std::fs::File;
use std::io::{self, BufRead, BufReader, Cursor, Read};

const BUFFER: usize = 64 * 1024;
const STREAM_ERROR: &str = "input or gzip error";
type Result<T> = std::result::Result<T, &'static str>;

#[derive(Default)]
struct Header {
    kind: String,
    uri: String,
    date: String,
    digest: Vec<u8>,
    lang: String,
    length: Option<u64>,
}

impl Header {
    fn field(&mut self, line: &mut [u8]) -> Result<()> {
        let split = line
            .iter()
            .position(|&b| b == b':')
            .ok_or("invalid header")?;
        if split == 0 {
            return Err("invalid header");
        }
        line[..split].make_ascii_lowercase();
        let raw = &line[split + 1..];
        let start = raw
            .iter()
            .position(|b| !matches!(b, b' ' | b'\t'))
            .unwrap_or(raw.len());
        let end = raw
            .iter()
            .rposition(|b| !matches!(b, b' ' | b'\t'))
            .map_or(start, |i| i + 1);
        let value = &raw[start..end];
        match &line[..split] {
            b"warc-type" => self.kind = String::from_utf8_lossy(value).to_ascii_lowercase(),
            b"warc-target-uri" => self.uri = String::from_utf8_lossy(value).into_owned(),
            b"warc-date" => self.date = String::from_utf8_lossy(value).into_owned(),
            b"warc-block-digest" => self.digest = value.into(),
            b"warc-identified-content-language" => {
                self.lang = String::from_utf8_lossy(value).into_owned()
            }
            b"content-length" => {
                if self.length.is_some()
                    || !(1..=12).contains(&value.len())
                    || !value.iter().all(u8::is_ascii_digit)
                {
                    return Err("invalid content-length");
                }
                self.length = Some(
                    value
                        .iter()
                        .fold(0, |n, digit| n * 10 + u64::from(digit - b'0')),
                );
            }
            _ => (),
        }
        Ok(())
    }

    fn record(self, config: &Config, matcher: &impl Matcher, totals: &mut Totals, payload: &[u8]) {
        let stats = &mut totals.stats;
        stats.records_total += 1;
        if self.length.unwrap() > MAX_RECORD {
            stats.skipped.oversized_record += 1;
            return;
        }
        if self.kind != "conversion" {
            if self.kind == "warcinfo" {
                stats.skipped.warcinfo += 1;
            } else {
                stats.skipped.other_warc_type += 1;
            }
            return;
        }
        let Some(host) = uri_host(&self.uri) else {
            stats.skipped.bad_uri += 1;
            return;
        };
        if self.lang.is_empty() {
            stats.lang_missing += 1;
            if config.lang != "any" {
                stats.skipped.lang_filtered += 1;
                return;
            }
        } else {
            let primary = self.lang.split(',').next().unwrap().trim_ascii();
            if config.lang == "any" || primary.eq_ignore_ascii_case(&config.lang) {
                stats.lang_matched += 1;
            } else {
                stats.lang_other += 1;
                stats.skipped.lang_filtered += 1;
                return;
            }
        }
        if !config.excluded.is_empty()
            && (config.excluded.contains(&host)
                || host
                    .match_indices('.')
                    .any(|(i, _)| config.excluded.contains(&host[i + 1..])))
        {
            stats.skipped.owned_domain += 1;
            return;
        }
        stats.dates(&self.date, &self.date);
        totals.digest(self.digest);
        totals.scan(config, matcher, host, &self.uri, payload);
    }
}

// Account for consumed bytes, independent of read-ahead and chunk size.
struct Framer<R> {
    input: R,
    line: Vec<u8>,
    bytes: u64,
}

impl<R: BufRead> Framer<R> {
    fn line(&mut self) -> Result<bool> {
        self.line.clear();
        let n = self
            .input
            .read_until(b'\n', &mut self.line)
            .map_err(|_| STREAM_ERROR)?;
        self.bytes += n as u64;
        if n == 0 {
            return Ok(false);
        }
        if self.line.pop() != Some(b'\n') {
            return Err("truncated line");
        }
        if self.line.last() == Some(&b'\r') {
            self.line.pop();
        }
        Ok(true)
    }

    fn exact(&mut self, mut out: &mut [u8]) -> Result<()> {
        while !out.is_empty() {
            let n = self.input.read(out).map_err(|_| STREAM_ERROR)?;
            if n == 0 {
                return Err("truncated record");
            }
            self.bytes += n as u64;
            out = &mut out[n..];
        }
        Ok(())
    }

    fn terminator(&mut self) -> Result<()> {
        let mut pair = [0; 2];
        self.exact(&mut pair)?;
        if &pair == b"\n\n" {
            return Ok(());
        }
        if &pair == b"\r\n" {
            self.exact(&mut pair)?;
            if &pair == b"\r\n" {
                return Ok(());
            }
        }
        Err("invalid terminator")
    }

    fn records(
        &mut self,
        config: &Config,
        matcher: &impl Matcher,
        totals: &mut Totals,
    ) -> Result<()> {
        let mut payload = Vec::new();
        let mut first = true;
        while self.line()? {
            if first && self.line.is_empty() {
                continue;
            }
            first = false;
            if self.line != b"WARC/1.0" && self.line != b"WARC/1.1" {
                return Err("invalid version");
            }
            let mut header = Header::default();
            loop {
                if !self.line()? {
                    return Err("truncated header");
                }
                if self.line.is_empty() {
                    break;
                }
                header.field(&mut self.line)?;
            }
            let length = header.length.ok_or("invalid content-length")?;
            if length > MAX_RECORD {
                let mut remaining = length;
                payload.resize(BUFFER, 0);
                while remaining != 0 {
                    let n = remaining.min(BUFFER as u64) as usize;
                    self.exact(&mut payload[..n])?;
                    remaining -= n as u64;
                }
                payload.clear();
            } else {
                payload.resize(length as usize, 0);
                self.exact(&mut payload)?;
            }
            self.terminator()?;
            header.record(config, matcher, totals, &payload);
            totals.stats.bytes_decompressed = self.bytes;
        }
        Ok(())
    }
}

fn frame(
    reader: impl Read,
    config: &Config,
    matcher: &impl Matcher,
    totals: &mut Totals,
) -> Result<()> {
    let mut framer = Framer {
        input: BufReader::with_capacity(BUFFER, reader),
        line: Vec::new(),
        bytes: 0,
    };
    let result = framer.records(config, matcher, totals);
    // A failed gzip read can expose different partial buffers across backends.
    // Only completed records have a reliable byte count in that case.
    if result != Err(STREAM_ERROR) {
        totals.stats.bytes_decompressed = framer.bytes;
    }
    result
}

// MultiGzDecoder interprets zero padding as a new header. On a decoder
// error, verify each member separately so only genuine padding is ignored.
// For non-seekable stdin we use this streaming path on the first pass.
struct PaddedMembers<R: BufRead>(Option<GzDecoder<R>>);

impl<R: BufRead> Read for PaddedMembers<R> {
    fn read(&mut self, out: &mut [u8]) -> io::Result<usize> {
        if out.is_empty() {
            return Ok(0);
        }
        while let Some(member) = self.0.as_mut() {
            let n = member.read(out)?;
            if n != 0 {
                return Ok(n);
            }
            let mut input = self.0.take().unwrap().into_inner();
            loop {
                let bytes = input.fill_buf()?;
                if bytes.is_empty() {
                    return Ok(0);
                }
                let zeros = bytes.iter().take_while(|&&b| b == 0).count();
                if zeros == 0 {
                    break;
                }
                input.consume(zeros);
            }
            self.0 = Some(GzDecoder::new(input));
        }
        Ok(0)
    }
}

fn stream(
    mut reader: impl Read,
    rewindable: bool,
    config: &Config,
    matcher: &impl Matcher,
    totals: &mut Totals,
) -> Result<()> {
    let mut prefix = Vec::with_capacity(2);
    reader
        .by_ref()
        .take(2)
        .read_to_end(&mut prefix)
        .map_err(|_| STREAM_ERROR)?;
    let gzip = prefix == [0x1f, 0x8b];
    let input = Cursor::new(prefix).chain(reader);
    if !gzip {
        return frame(input, config, matcher, totals);
    }
    let buffered = BufReader::with_capacity(BUFFER, input);
    if rewindable {
        frame(MultiGzDecoder::new(buffered), config, matcher, totals)
    } else {
        frame(
            PaddedMembers(Some(GzDecoder::new(buffered))),
            config,
            matcher,
            totals,
        )
    }
}

pub(super) fn process(
    path: &str,
    config: &Config,
    matcher: &impl Matcher,
    totals: &mut Totals,
) -> Result<()> {
    if path == "-" {
        return stream(io::stdin().lock(), false, config, matcher, totals);
    }
    let open = || File::open(path).map_err(|_| "input error");
    let input = open()?;
    let regular = input.metadata().is_ok_and(|m| m.is_file());
    let result = stream(input, regular, config, matcher, totals);
    if regular && result == Err(STREAM_ERROR) {
        *totals = Totals::new(config);
        return stream(open()?, false, config, matcher, totals);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::Alias;
    use flate2::{Compression, write::GzEncoder};
    use std::io::Write;

    struct Check;
    impl Matcher for Check {
        fn build(_: Vec<Alias>) -> std::result::Result<Self, String> {
            Ok(Self)
        }
        fn count(&self, payload: &[u8], counts: &mut [u64]) {
            counts[0] += u64::from(payload.starts_with(b"hit"));
        }
    }

    struct Chunks<'a>(&'a [u8], usize);
    impl Read for Chunks<'_> {
        fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
            let n = buf.len().min(self.1);
            self.0.read(&mut buf[..n])
        }
    }

    fn parse(bytes: &[u8], size: usize) -> Result<Totals> {
        let (config, _) =
            Config::parse(["--brand", "hit", "-"].into_iter().map(str::to_string)).unwrap();
        let mut totals = Totals::new(&config);
        stream(Chunks(bytes, size), true, &config, &Check, &mut totals)?;
        Ok(totals)
    }

    fn record(kind: &str, body: &[u8]) -> Vec<u8> {
        let mut data = format!("WARC/1.0\r\nWARC-Type: {kind}\r\nWARC-Target-URI: https://x.test\r\nContent-Length: {}\r\n\r\n",body.len()).into_bytes();
        data.extend(body);
        data.extend(b"\r\n\r\n");
        data
    }

    fn member(data: &[u8]) -> Vec<u8> {
        let mut gz = GzEncoder::new(Vec::new(), Compression::fast());
        gz.write_all(data).unwrap();
        gz.finish().unwrap()
    }

    #[test]
    fn chunk_invariance_and_embedded_version() {
        let mut data = b"\n\r\n".to_vec();
        let mut body = b"hit\r\n\r\nWARC/1.0\r\n".to_vec();
        body.resize(131_071, 0xff);
        data.extend(record("conversion", &body));
        data.extend(record("warcinfo", b"hit"));
        data.extend(record("conversion", b"hit"));
        for chunk in [1, 2, 7, 4095, 65535] {
            let totals = parse(&data, chunk).unwrap();
            assert_eq!(totals.stats.bytes_decompressed, data.len() as u64);
            assert_eq!(totals.stats.records_total, 3);
            assert_eq!(totals.stats.skipped.warcinfo, 1);
            assert_eq!(totals.pages, [2]);
        }
    }

    #[test]
    fn lengths_and_truncation() {
        for value in [
            "",
            "-1",
            "+2",
            "3.0",
            "0000000000000",
            "18446744073709551616",
        ] {
            let data = format!("WARC/1.0\nContent-Length: {value}\n\n\n\n");
            assert_eq!(
                parse(data.as_bytes(), 2).err(),
                Some("invalid content-length")
            );
        }
        let mut data = record("conversion", b"hit");
        let end = data.len();
        for missing in 1..=7 {
            assert!(parse(&data[..end - missing], 1).is_err());
        }
        data[end - 1] = b'!';
        assert_eq!(parse(&data, 1).err(), Some("invalid terminator"));
    }

    #[test]
    fn oversized_precedes_warcinfo_and_resumes() {
        let mut data = record("warcinfo", &vec![b'x'; MAX_RECORD as usize + 1]);
        data.extend(record("conversion", b"hit"));
        let totals = parse(&data, 4095).unwrap();
        assert_eq!(totals.stats.skipped.oversized_record, 1);
        assert_eq!(totals.stats.skipped.warcinfo, 0);
        assert_eq!(totals.stats.records_total, 2);
        assert_eq!(totals.pages, [1]);
    }

    #[test]
    fn gzip_member_boundaries_crc_and_truncation() {
        let record = record("conversion", b"hit");
        let mut data = member(&record[..5]);
        data.extend(member(&record[5..]));
        for chunk in [1, 2, 7, 4095, 65535] {
            assert_eq!(parse(&data, chunk).unwrap().pages, [1]);
        }
        let n = data.len();
        assert!(parse(&data[..n - 1], 2).is_err());
        data[n - 8] ^= 1;
        assert!(parse(&data, 7).is_err());
    }
}
