#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SESSION_DIR="$ROOT/.omp-sessions"
OUT_DIR="$ROOT/docs/ai-sessions"
mkdir -p "$OUT_DIR"

sanitize_html() {
  local target="$1"
  USER_HOME="$HOME" /usr/bin/perl -i -pe '
    my $home = $ENV{"USER_HOME"} // "";
    if (length($home) > 1) {
      s/\Q$home\E/~/g;
      (my $enc = $home) =~ s/\//%2F/g;
      s/\Q$enc\E/%7E/gi;
    }
    s{/Users/[A-Za-z0-9._-]+}{~}g;
    s{%2FUsers%2F[A-Za-z0-9._-]+}{%7E}gi;
    s{\b(sk-ant-api\d*-[A-Za-z0-9_-]{16,}|sk-proj-[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{20,}|xai-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|ya29\.[A-Za-z0-9._-]+)}{[REDACTED_SECRET]}g;
    s{(Bearer\s+)[A-Za-z0-9._~+/=-]{20,}}{${1}[REDACTED_TOKEN]}gi;
    s{([A-Za-z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD)\s*[:=]\s*["\x27]?)[A-Za-z0-9._~+/=-]{12,}}{${1}[REDACTED_SECRET]}gi;
  ' "$target"
}

rm -f "$OUT_DIR"/*.html

count=0
links=""
while IFS= read -r -d '' file; do
  rel="${file#$SESSION_DIR/}"
  slug="$(printf '%s' "${rel%.jsonl}" | tr '/ ' '__')"
  out="$OUT_DIR/${slug}.html"
  omp --export "$file" "$out" >/dev/null
  sanitize_html "$out"
  links="${links}<li><a href=\"${slug}.html\">${rel}</a></li>\n"
  count=$((count + 1))
done < <(find "$SESSION_DIR" -maxdepth 1 -type f -name '*.jsonl' -print0 | sort -z)

if ((count == 0)); then
  echo "No root .jsonl sessions found in $SESSION_DIR"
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
  <p>Exported and sanitized from root sessions in <code>.omp-sessions/</code> ($count session file(s)).</p>
  <ul>
$(printf "%b" "$links")
  </ul>
</body>
</html>
HTML

sanitize_html "$OUT_DIR/index.html"
echo "Exported and sanitized $count session(s) to $OUT_DIR/index.html"
