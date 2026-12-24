#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# The OMP viewer embeds the full session as base64. Never publish that payload.
exec python3 - "$ROOT" <<'PY'
import json
import re
import sys
from datetime import datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

root = Path(sys.argv[1])
out = root / "docs/ai-sessions"
sources = sorted((root / ".omp-sessions").glob("*.jsonl"))
if not sources:
    sys.exit("No root sessions found; existing export unchanged.")
if out.parent.is_symlink() or out.is_symlink() or sources[0].parent.is_symlink():
    sys.exit("Use local session and export directories, not links.")

zone = ZoneInfo("America/Sao_Paulo")
private = re.compile(r"""(?ix)
    -----BEGIN[^\n]*PRIVATE[ ]KEY-----.*?(?:-----END[^\n]*PRIVATE[ ]KEY-----|\Z)
    | (?:/|%2f)(?:Users|home)(?:/|%2f)[\w.%-]+
    | (?:postgres(?:ql)?://|/private/var/|/tmp/|https?://[^\s/]+@)\S+
    | (?:sk-|xai-|AIza|gh[pousr]_|github_pat_|ya29\.)[\w.-]{10,}
    | \b(?:Bearer|Basic)\s+\S+
    | \b[\w-]*(?:API[ _-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD)["']?\s*[:=]\s*
      (?:"[^"]*"|'[^']*'|[^\s,;}]+)
    | (?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}
    | [a-z0-9/+_=-]{100,}
""", re.DOTALL)
# Some providers put a private block inside an otherwise ordinary text part.
internal = re.compile(r"<\s*/?\s*(?:think(?:ing)?|analysis|system(?:-reminder)?|developer|irc)\b", re.I)
marker = '<!-- clara-payables: public session export -->'
header = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>AI Session History — Clara Payables</title>
<style>body{max-width:76ch;margin:2rem auto;padding:0 1rem;font:16px/1.55 system-ui;
color:#142744;overflow-wrap:anywhere}h1{font-size:1.5rem}p{white-space:pre-wrap}
time,details{color:#435570;font-size:.9rem}a{color:#254e99}</style><main>
"""
notice = ("Root sessions · São Paulo time. Public dialogue and tool names only. "
          "Private context, tool inputs and results are omitted. Review before sharing.")


def redact(text):
    public = private.sub("[redacted]", text.replace(str(Path.home()), "~"))
    if private.search(public):
        sys.exit("Sensitive pattern remains; existing export unchanged.")
    return escape(public)


def render(source, target):
    tools = []
    messages = 0
    with source.open(encoding="utf-8") as lines, target.open("w", encoding="utf-8") as page:
        print(header, marker, '<a href="index.html">All sessions</a>', f'<h1>{source.stem}</h1>', notice, file=page)

        def flush_tools():
            if tools:
                print(f"<details><summary>{len(tools)} tool calls</summary>",
                      ", ".join(tools), "</details>", file=page)
                tools.clear()

        for line in lines:
            entry = json.loads(line)
            if entry["type"] == "custom_message" and entry.get("customType") == "skill-prompt":
                role, text = "user", entry["details"]["args"]
            elif entry["type"] == "message":
                msg = entry["message"]
                role = msg["role"]
                if role not in ("user", "assistant"):
                    continue
                parts = msg["content"]
                if isinstance(parts, str):
                    text = parts
                else:
                    text = "\n".join(p["text"] for p in parts if p["type"] == "text")
                    for p in parts:
                        if p["type"] == "toolCall":
                            name = p["name"]
                            tools.append(redact(name) if re.fullmatch("[a-z_]{1,32}", name) else "tool")
            else:
                continue
            if not text.strip() or internal.search(text):
                continue
            flush_tools()
            stamp = datetime.fromisoformat(entry["timestamp"])
            if stamp.utcoffset() is None:
                sys.exit("Missing timestamp offset; existing export unchanged.")
            stamp = stamp.astimezone(zone)
            messages += 1
            print(f'<section id="entry-{messages}"><hr><strong>{role.capitalize()}</strong>',
                  f'<time>{stamp:%Y-%m-%d %H:%M:%S}</time>',
                  f'<p>{redact(text)}</p></section>', file=page)
        flush_tools()
        if not messages:
            sys.exit("No public dialogue in a session; existing export unchanged.")
        print("</main></html>", file=page)


out.mkdir(parents=True, exist_ok=True)
# Finish every input before replacing any page. Publish the index last.
with TemporaryDirectory(dir=out) as tmp:
    stage = Path(tmp)
    links = []
    names = {"index.html"}
    for source in sources:
        name = source.stem + ".html"
        if (source.is_symlink() or not source.is_file() or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", source.stem)
                or name.lower() in names or private.search(source.stem)):
            sys.exit("Unsafe session filename; existing export unchanged.")
        names.add(name.lower())
        render(source, stage / name)
        links.append(f'<li><a href="{name}">{source.stem}</a></li>')
    index = stage / "index.html"
    index.write_text(header + "<h1>AI Session History</h1>" + notice + "<ul>"
                     + "\n".join(links) + "</ul></main></html>", encoding="utf-8")
    # Never remove an unrelated neighbor when a root session disappears.
    stale = []
    for old in out.glob("*.html"):
        if old.name.lower() not in names and not old.is_symlink() and old.is_file():
            with old.open("rb") as stream:
                if marker.encode() in stream.read(1024):
                    stale.append(old)
    for page in stage.iterdir():
        target = out / page.name
        if target.is_symlink() or (target.exists() and not target.is_file()):
            sys.exit("Unsafe output path; existing export unchanged.")
    for source in sources:
        page = stage / (source.stem + ".html")
        page.replace(out / page.name)
    index.replace(out / index.name)
    for old in stale:
        old.unlink()
print(f"Exported {len(sources)} public session(s) to {out}/index.html")
PY
