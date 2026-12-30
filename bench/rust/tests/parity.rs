use flate2::{Compression, write::GzEncoder};
use std::{fs, io::Write, path::Path, process::Command};

const SAMPLE: &[u8] = include_bytes!("../../fixtures/sample.warc.wet");
const BRANDS: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../fixtures/brands.json");
const R1: &str = env!("CARGO_BIN_EXE_mention-gap-r1");
const R2: &str = env!("CARGO_BIN_EXE_mention-gap-r2");

fn member(bytes: &[u8]) -> Vec<u8> {
    let mut encoder = GzEncoder::new(vec![], Compression::fast());
    encoder.write_all(bytes).unwrap();
    encoder.finish().unwrap()
}

fn run(binary: &str, path: &Path, success: bool) -> Vec<u8> {
    let result = Command::new(binary)
        .args(["--brands-file", BRANDS])
        .arg(path)
        .output()
        .unwrap();
    assert_eq!(
        result.status.code(),
        Some(if success { 0 } else { 1 }),
        "{result:?}"
    );
    result.stdout
}

#[test]
fn multi_member_json_identical() {
    let path = std::env::temp_dir().join(format!("mention-gap-{}.bin", std::process::id()));
    let mut data = member(&SAMPLE[..137]);
    data.extend(member(&SAMPLE[137..]));
    fs::write(&path, &data).unwrap();
    let r1 = run(R1, &path, true);
    assert_eq!(r1, run(R2, &path, true));
    assert_eq!(r1, include_bytes!("../../fixtures/expected.json"));
    data.extend([0; 20]);
    fs::write(&path, &data).unwrap();
    assert_eq!(r1, run(R2, &path, true));
    data.push(1);
    fs::write(&path, data).unwrap();
    assert_eq!(run(R1, &path, false), run(R2, &path, false));
    fs::remove_file(path).unwrap();
}
