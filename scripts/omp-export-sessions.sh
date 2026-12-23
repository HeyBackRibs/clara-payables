#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SESSION_DIR="$ROOT/.omp-sessions"
OUT_DIR="$ROOT/docs/ai-sessions"
mkdir -p "$OUT_DIR"

count=0
links=""
while IFS= read -r -d '' file; do
  rel="${file#$SESSION_DIR/}"
  slug="$(printf '%s' "${rel%.jsonl}" | tr '/ ' '__')"
  out="$OUT_DIR/${slug}.html"
  omp --export "$file" "$out" >/dev/null
  links="${links}<li><a href=\"${slug}.html\">${rel}</a></li>\n"
  count=$((count + 1))
done < <(find "$SESSION_DIR" -type f -name '*.jsonl' -print0 | sort -z)

if ((count == 0)); then
  echo "No .jsonl sessions found in $SESSION_DIR"
  exit 0
fi

cat <<HTML > "$OUT_DIR/index.html"
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>AI Session History — Clara Payables</title>
  <style>body{font-family:system-ui,sans-serif;max-width:780px;margin:2rem auto;padding:0 1rem;line-height:1.5}li{margin:.4rem 0}</style>
</head>
<body>
  <h1>AI Session History</h1>
  <p>Exported from <code>.omp-sessions/</code> ($count session file(s)).</p>
  <ul>
$(printf "%b" "$links")
  </ul>
</body>
</html>
HTML

echo "Exported $count session(s) to $OUT_DIR/index.html"
