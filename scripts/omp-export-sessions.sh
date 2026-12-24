#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# The OMP viewer embeds the full session as base64. Never publish that payload.
exec python3 - "$ROOT" "$@" <<'PY'
import fcntl
import json
import os
import re
import shutil
import sys
from datetime import datetime
from hashlib import sha256
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from urllib.parse import unquote
from zoneinfo import ZoneInfo

root = Path(sys.argv[1])
out = root / "docs/ai-sessions"
# Serialize selection, staging and cleanup, including concurrent refreshes.
lock = (root / "scripts/omp-export-sessions.sh").open("rb")
fcntl.flock(lock, fcntl.LOCK_EX)
exporter = sha256(lock.read()).digest()
sessions = root / ".omp-sessions"
selection = {}
for line in (root / "scripts/public-sessions.txt").read_text(encoding="utf-8").splitlines():
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*(?: @[0-9a-f]{8})?(?: [0-9a-f]{8})*", line):
        sys.exit("Invalid session selection.")
    stem, *ids = line.split()
    if stem in selection:
        sys.exit("Duplicate selected session.")
    through = ids.pop(0)[1:] if ids and ids[0].startswith("@") else None
    selection[stem] = through, set(ids), sha256(exporter + line.encode()).hexdigest()
if (selection and sys.argv[2:]) or (not selection and sys.argv[2:] != ["--retire-all"]):
    sys.exit("Use --retire-all only with an empty selection to withdraw the full archive.")
if out.parent.is_symlink() or out.is_symlink() or sessions.is_symlink():
    sys.exit("Use local session and export directories, not links.")

zone = ZoneInfo("America/Sao_Paulo")
# A secret may span lines, Markdown fences or multiple text parts. Withhold
# the entire message on a credential signal rather than guessing where it ends.
sensitive = re.compile(r"""(?ix)
    -----BEGIN[^\n]*PRIVATE[ ]KEY
    | postgres(?:ql)?:// | \b[a-z][\w+.-]{0,31}://\S*(?:@|%(?:25)*40)
    | --[\w-]*(?:api[-_]?key|secret|token|password|passwd|authorization)(?:\s|=)
    | \b(?:eyJ[\w-]*\.[\w-]+\.[\w-]+|xox[abprs]-|hooks\.slack\.com/)
    | https?://[^\s?#]*[?#]\S*[\w+/=-]{48,}
    | \b(?:Bearer|Basic)\s
    | \b[\w-]*(?:(?:API|PRIVATE|ACCESS|SECRET)[ _-]?KEY|SECRET|TOKEN|PASSWORD|PASSWD|AUTHORIZATION)
      [\s"'`*_\\\]]*[:=]
    | (?:(?<![a-z0-9])sk-|xai-|AIza|gh[pousr]_|github_pat_|ya29\.)[\w.-]{10,}
""")
private = re.compile(r"""(?ix)
    (?:/|%2f)(?:Users|home)(?:/|%2f)[\w.%-]+
    | (?:/private/var/|/tmp/)\S+
    | (?<![\w.+%-])[\w.+%-]+@[\w.-]+\.[a-z]{2,}
""")
opaque = re.compile(r"https?://[^\s?#]+|([a-z0-9/+_=-]{100,})", re.I)
internal = re.compile(r"<\s*/?\s*(?:think(?:ing)?|analysis|system|developer|irc)(?![a-z0-9])", re.I)
marker = '<!-- clara-payables: public session export v7 -->'
previous = tuple(f'<!-- clara-payables: public session export{version} -->' for version in ("", " v2", " v3", " v4", " v5", " v6"))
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
    # Decode only for inspection. Public links and code must keep their spelling.
    value = text
    for _ in range(4):
        if (any(m[1] for m in opaque.finditer(value)) or internal.search(value)
                or sensitive.search(value) or private.search(value)):
            return "[redacted]"
        decoded = re.sub(r"\\[nrt]", " ", unquote(value))
        if decoded == value:
            return escape(text)
        value = decoded
    return "[redacted]"


def records(lines, through):
    for line in lines:
        entry = json.loads(line)
        yield entry
        if through and entry.get("id") == through:
            return
    if through:
        sys.exit("Missing reviewed cutoff; existing export unchanged.")


def render(source, target, through, excludes, policy):
    tools = []
    messages = 0
    with source.open(encoding="utf-8") as lines, target.open("w", encoding="utf-8") as page:
        print(header, marker, f'<!-- {policy} -->', '<a href="index.html">All sessions</a>', f'<h1>{source.stem}</h1>', notice, file=page)

        def flush_tools():
            if tools:
                print(f"<details><summary>{len(tools)} tool calls</summary>",
                      ", ".join(tools), "</details>", file=page)
                tools.clear()

        omitted = set()
        for entry in records(lines, through):
            if entry.get("id") in excludes:
                omitted.add(entry["id"])
                continue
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
                    spans = [p["text"] for p in parts if p["type"] == "text"]
                    text = "\n".join(spans)
                    if len(spans) > 1 and redact("".join(spans)) == "[redacted]":
                        text = "[redacted]"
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
        if omitted != excludes:
            sys.exit("Missing reviewed message IDs; existing export unchanged.")
        flush_tools()
        if not messages:
            sys.exit("No public dialogue in a session; existing export unchanged.")
        print("</main></html>", file=page)
    with target.open("ab") as page:
        page.write(checksum(target.read_bytes()))


def checksum(body):
    return f"<!-- sha256:{sha256(body).hexdigest()} -->\n".encode()


def verified_copy(path, policy):
    # Detect a partial or altered file when the original session isn't local.
    if not path.is_file():
        return False
    body, _, trailer = path.read_bytes().rpartition(b"</main></html>\n")
    return (body.startswith(f"{header} {marker} <!-- {policy} -->".encode())
            and b'<section id="entry-1">' in body
            and trailer == checksum(body + b"</main></html>\n"))


def publish(stage, archived):
    # Keep recovery copies outside the disposable staging tree until commit or restoration.
    backup = Path(mkdtemp(dir=stage.parent, prefix=".archive-recovery-"))
    replaced = []
    retired = []
    selected = {stem + ".html" for stem in selection}
    try:
        for name in [*(stem + ".html" for stem in selection), "index.html"]:
            page = stage / name
            if not page.exists():
                continue
            dest = out / name
            prior = None
            if dest.exists():
                # Discover the actual old spelling on case-insensitive filesystems.
                prior = next((out / n for n in archived if n.lower() == name.lower()
                              and (out / n).samefile(dest)), dest)
                os.link(prior, backup / prior.name)
            replaced.append((dest, prior))
            page.replace(dest)
            if prior and dest != prior:
                prior.rename(dest)
        for old in out.iterdir():
            if old.name in archived and old.name not in selected:
                retired.append(old)
                old.replace(backup / old.name)
    except (OSError, KeyboardInterrupt):
        try:
            for old in retired:
                saved = backup / old.name
                if saved.exists():
                    saved.replace(old)
            for dest, prior in reversed(replaced):
                if prior:
                    (backup / prior.name).replace(prior)
                    if prior != dest:
                        dest.rename(prior)
                else:
                    dest.unlink(missing_ok=True)
        except (OSError, KeyboardInterrupt) as exc:
            raise RuntimeError(f"Archive restoration incomplete. Preserve {backup} for recovery.") from exc
        shutil.rmtree(backup)
        raise
    shutil.rmtree(backup)


out.mkdir(parents=True, exist_ok=True)
# A checkout without local sessions only ever stages the index.
with TemporaryDirectory(dir=sessions if sessions.is_dir() else root, prefix=".export-") as tmp:
    stage = Path(tmp)
    links = []
    names = {"index.html"}
    # Unmarked viewer pages can embed an entire private session. Never silently retain one.
    archived = set()
    for old in out.iterdir():
        if old.is_dir() or old.is_symlink():
            sys.exit(f"Move unexpected directory or link {old.name!r} out of the archive before refreshing.")
        if old.suffix.lower() not in (".html", ".htm"):
            continue
        if not old.is_file():
            sys.exit("Unsafe output path; existing export unchanged.")
        if old.name == "index.html":
            continue
        with old.open("rb") as stream:
            prefix = stream.read(1024)
        current = prefix.startswith((header + " " + marker).encode())
        if not current and not any(prefix.startswith((header + " " + old).encode()) for old in previous):
            sys.exit("Move legacy HTML outside docs/ai-sessions before refreshing; existing export unchanged.")
        archived.add(old.name)
    for stem, (through, excludes, policy) in selection.items():
        name = stem + ".html"
        if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", stem)
                or name.lower() in names or private.search(stem) or sensitive.search(stem)
                or any(m[1] for m in opaque.finditer(stem))):
            sys.exit("Unsafe session filename; existing export unchanged.")
        names.add(name.lower())
        source = sessions / (stem + ".jsonl")
        if source.is_symlink() or (source.exists() and not source.is_file()):
            sys.exit("Unsafe session source; existing export unchanged.")
        if source.is_file():
            render(source, stage / name, through, excludes, policy)
        elif name not in archived or not verified_copy(out / name, policy):
            sys.exit("Missing or outdated archive. Restore the selected source and regenerate before publication.")
        links.append(f'<li><a href="{name}">{stem}</a></li>')
    index = stage / "index.html"
    index.write_text(header + "<h1>AI Session History</h1>" + notice + "<ul>"
                     + "\n".join(links) + "</ul></main></html>", encoding="utf-8")
    publish(stage, archived)
print(f"Exported {len(selection)} public session(s) to {out}/index.html")
PY
