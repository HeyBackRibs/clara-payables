#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# The OMP viewer embeds the full session as base64. Never publish that payload.
exec python3 - "$ROOT" "$@" <<'PY'
import fcntl
import json
import re
import sys
from datetime import datetime
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import unquote
from zoneinfo import ZoneInfo

root = Path(sys.argv[1])
out = root / "docs/ai-sessions"
# Serialize selection, staging and cleanup, including concurrent refreshes.
lock = (root / "scripts/omp-export-sessions.sh").open("rb")
fcntl.flock(lock, fcntl.LOCK_EX)
sessions = root / ".omp-sessions"
selection = (root / "scripts/public-sessions.txt").read_text(encoding="utf-8").splitlines()
if (selection and sys.argv[2:]) or (not selection and sys.argv[2:] != ["--retire-all"]):
    sys.exit("Use --retire-all only with an empty selection to withdraw the full archive.")
if out.parent.is_symlink() or out.is_symlink() or sessions.is_symlink():
    sys.exit("Use local session and export directories, not links.")

zone = ZoneInfo("America/Sao_Paulo")
private = re.compile(r"""(?ix)
    -----BEGIN[^\n]*PRIVATE[ ]KEY-----.*?(?:-----END[^\n]*PRIVATE[ ]KEY-----|\Z)
    | (?:/|%2f)(?:Users|home)(?:/|%2f)[\w.%-]+
    | (?:postgres(?:ql)?://|/private/var/|/tmp/|https?://[^\s/]+@)\S+
    | (?:(?<![a-z0-9])sk-|xai-|AIza|gh[pousr]_|github_pat_|ya29\.)[\w.-]{10,}
    | \b(?:Bearer|Basic)\s+[^\r\n]+
    | \b[\w-]*(?:API[ _-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|AUTHORIZATION)["'`*_]*\s*[:=]\s*[^\r\n]+
    | (?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}
    | [a-z0-9/+_=-]{100,}
""", re.DOTALL)
# Some providers put a private block inside an otherwise ordinary text part.
internal = re.compile(r"<\s*/?\s*(?:think(?:ing)?|analysis|system(?:-reminder)?|developer|irc)\b", re.I)
old_marker = '<!-- clara-payables: public session export -->'
marker = '<!-- clara-payables: public session export v2 -->'
header = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>AI Session History — Clara Payables</title>
<style>body{max-width:76ch;margin:2rem auto;padding:0 1rem;font:16px/1.55 system-ui;
color:#142744;overflow-wrap:anywhere}h1{font-size:1.5rem}p{white-space:pre-wrap}
time,details{color:#435570;font-size:.9rem}a{color:#254e99}</style><main>
"""
notice = ("Selected sessions · São Paulo time. Public dialogue and tool names only. "
          "Private context, tool inputs and results are omitted. Review before sharing.")


def redact(text):
    # Normalize escaped delimiters before matching, then consume whole credential
    # lines. A Markdown word or scheme is never a safe end for a credential.
    value = text
    for _ in range(4):
        decoded = unquote(value)
        if decoded == value:
            break
        value = decoded
    else:
        return "[redacted]"
    value = re.sub(r"\\[nrt]", " ", value).replace(str(Path.home()), "~")
    if internal.search(value):
        return "[redacted]"
    public = private.sub("[redacted]", value)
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
            calls = []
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
                        if role == "assistant" and p["type"] == "toolCall":
                            name = p["name"]
                            calls.append(redact(name) if re.fullmatch("[a-z_]{1,32}", name) else "tool")
            else:
                continue
            if not text.strip() or internal.search(text):
                tools.extend(calls)
                continue
            flush_tools()
            tools.extend(calls)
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
    # Unmarked viewer pages can embed an entire private session. Never silently retain one.
    archived = {}
    for old in out.iterdir():
        if old.suffix.lower() not in (".html", ".htm"):
            continue
        if old.is_symlink() or not old.is_file():
            sys.exit("Unsafe output path; existing export unchanged.")
        if old.name == "index.html":
            continue
        with old.open("rb") as stream:
            prefix = stream.read(1024)
        current = prefix.startswith((header + " " + marker).encode())
        if not current and not prefix.startswith((header + " " + old_marker).encode()):
            sys.exit("Move legacy HTML outside docs/ai-sessions before refreshing; existing export unchanged.")
        archived[old.name] = current
    for stem in selection:
        name = stem + ".html"
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", stem)
                or name.lower() in names or private.search(stem)):
            sys.exit("Unsafe session filename; existing export unchanged.")
        names.add(name.lower())
        source = sessions / (stem + ".jsonl")
        if source.is_symlink() or (source.exists() and not source.is_file()):
            sys.exit("Unsafe session source; existing export unchanged.")
        if source.is_file():
            render(source, stage / name)
        elif not archived.get(name):
            sys.exit("Missing or outdated archive. Restore the selected source and regenerate before publication.")
        links.append(f'<li><a href="{name}">{stem}</a></li>')
    index = stage / "index.html"
    index.write_text(header + "<h1>AI Session History</h1>" + notice + "<ul>"
                     + "\n".join(links) + "</ul></main></html>", encoding="utf-8")
    for stem in selection:
        page = stage / (stem + ".html")
        if page.exists():
            page.replace(out / page.name)
    index.replace(out / index.name)
    # Only removal from the explicit list retires an archive, not a missing local log.
    for name in archived:
        if name.lower() not in names:
            (out / name).unlink()
print(f"Exported {len(selection)} public session(s) to {out}/index.html")
PY
