#!/usr/bin/env bash
# Reproducible seeded sampler for Common Crawl CC-MAIN-2026-51 WET files.
# Usage: scripts/fetch_cc_sample.sh [COUNT=20] [SEED=20261230] [OUT_DIR=./cc-sample]
set -euo pipefail

COUNT="${1:-20}"
SEED="${2:-20261230}"
OUT_DIR="${3:-./cc-sample}"
CRAWL="${CC_CRAWL:-CC-MAIN-2026-51}"
BASE_URL="https://data.commoncrawl.org"

mkdir -p "$OUT_DIR"

PATHS_FILE="$OUT_DIR/wet.paths"
if [ ! -s "$PATHS_FILE" ]; then
  echo "Downloading $CRAWL wet.paths.gz..."
  curl -fsSL --retry 4 --retry-delay 2 "$BASE_URL/crawl-data/$CRAWL/wet.paths.gz" | gunzip > "$PATHS_FILE.tmp"
  mv "$PATHS_FILE.tmp" "$PATHS_FILE"
fi

SELECTED_FILE="$OUT_DIR/selected_${CRAWL}_${COUNT}_seed${SEED}.paths"
python3 - "$PATHS_FILE" "$COUNT" "$SEED" "$SELECTED_FILE" <<'PY'
import random, sys
paths_file, count_s, seed_s, out_file = sys.argv[1:5]
count = int(count_s)
seed = int(seed_s)
lines = [l.strip() for l in open(paths_file) if l.strip()]
# Group by segment so we draw across distinct crawl segments first
by_seg = {}
for p in lines:
    parts = p.split("/")
    seg = parts[3] if len(parts) > 3 else "default"
    by_seg.setdefault(seg, []).append(p)

rng = random.Random(seed)
segs = sorted(by_seg.keys())
rng.shuffle(segs)
picked = []
round_idx = 0
while len(picked) < count:
    added = False
    for seg in segs:
        bucket = by_seg[seg]
        if round_idx == 0:
            rng.shuffle(bucket)
        if round_idx < len(bucket):
            picked.append(bucket[round_idx])
            added = True
            if len(picked) == count:
                break
    if not added:
        break
    round_idx += 1

picked.sort()
with open(out_file, "w") as f:
    for p in picked:
        f.write(p + "\n")
print(f"Selected {len(picked)} WET files across {min(len(segs), len(picked))} distinct segments -> {out_file}")
PY

idx=0
while IFS= read -r relpath; do
  [ -n "$relpath" ] || continue
  fname=$(printf "wet-%03d.warc.wet.gz" "$idx")
  dst="$OUT_DIR/$fname"
  if [ -s "$dst" ] && gzip -t "$dst" 2>/dev/null; then
    echo "[$idx/$COUNT] cached ok: $dst"
  else
    url="$BASE_URL/$relpath"
    echo "[$idx/$COUNT] fetching $url"
    for attempt in 1 2 3 4 5; do
      if curl -fsSL --connect-timeout 20 --max-time 240 -A "Presscart-MentionGap/0.1" "$url" -o "$dst.tmp" && gzip -t "$dst.tmp"; then
        mv "$dst.tmp" "$dst"
        break
      fi
      rm -f "$dst.tmp"
      sleep $((attempt * 3))
    done
    if [ ! -s "$dst" ]; then
      echo "ERROR: failed to download or verify $url" >&2
      exit 1
    fi
  fi
  idx=$((idx + 1))
done < "$SELECTED_FILE"

shasum -a 256 "$OUT_DIR"/wet-*.warc.wet.gz > "$OUT_DIR/SHA256SUMS.txt"
echo "Done. Verified $idx WET files in $OUT_DIR (checksums in $OUT_DIR/SHA256SUMS.txt)."
