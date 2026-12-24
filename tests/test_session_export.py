import json
import re
import shutil
import subprocess
from html import unescape
from pathlib import Path
from urllib.parse import unquote


def message(role, content, **metadata):
    return {
        "type": "message",
        "message": {"role": role, "content": content, **metadata},
    }


def test_offline_export_filters_transcript_and_keeps_last_good_copy(tmp_path):
    script = Path("scripts/omp-export-sessions.sh")
    (tmp_path / script.parent).mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[1] / script, tmp_path / script)
    manifest = tmp_path / script.parent / "public-sessions.txt"
    manifest.write_text("a deadbeef\n")
    sessions = tmp_path / ".omp-sessions"
    sessions.mkdir()
    key_type = "PRIVATE KEY"
    key_body = "U3ludGhldGljS2V5"
    pem = f"-----BEGIN {key_type}-----\n{key_body}\n-----END {key_type}-----"
    bearer = "Q7w2R9m3X8p4"
    basic = "VGVzdDpFeGFtcGxl"
    public_url = (
        "https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/"
        "managing-protected-branches/about-protected-branches"
    )
    clean_text = r"See https://example.test/a%2Fb?q=two%20words and literal \n here"
    clean_json = r"{\"color\": \"apricot\"}"
    aggregate = "Internal survey: 417 of 593 respondents chose apricot."
    credentials = (
        "client --password private-example",
        "client --api-key private-example",
        "Q" * 100_000,
        f"Authorization: Bearer private-bearer-{'B' * 24}",
        "password=private-password-012345",
        f"access_token: Bearer {bearer}",
        f"TOKEN=Basic {basic}",
        f"**TOKEN**: **Bearer {bearer}**",
        f"**TOKEN**: **Basic {basic}**",
        "PASSWORD=`private-first private-second`",
        "TOKEN=`private-left,private-right`",
        f"Bearer%20ghp_{'G' * 36}",
        f"value%3Dghp_{'H' * 36}",
        f"line\\nghp_{'J' * 36}",
        f"use%20sk-{'K' * 32}",
        "**Password:** `private-value`",
        "**Password**: `private-value`",
        f'CLIENT_SECRET="{pem}"',
        f"PRIVATE_KEY:\n{pem}",
        'PASSWORD="private-start\nprivate-middle\nprivate-end"',
        "PRIVATE_KEY='private-top\nprivate-bottom'",
        "CLIENT_SECRET:\n```\nprivate-fenced\nprivate-tail\n```",
        "http://private-web:private-left%2Fprivate-right@127.0.0.1/",
        "postgresql://private-db:private-one%20private-two%0Aprivate-three@db.test/db",
        "https://private-nested:private-prefix%252Fprivate-suffix@example.test/",
        "custom+transport://private-account:private-pass@host.test/",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJzeW50aGV0aWMifQ." + "S" * 43,
        "xoxb-" + "1" * 12 + "-" + "2" * 12 + "-" + "L" * 24,
        "https://hooks.slack.com/services/T12345678/B12345678/" + "W" * 24,
        "https://example.test/path?ref=" + "aB3z" * 16,
        "https://example.test/path#" + "xY7q" * 16,
        f"Using sk-{'X' * 32}",
        pem,
        'TOKEN=private-first PASSWORD="private-start\nprivate-continuation\nprivate-end"',
        "SECRET_KEY=private-secret",
        'os.environ["TOKEN"] = "private-environment"',
        "config['password'] = 'private-config'",
        r"{\"password\": \"private-escaped\"}",
        "-----BEGIN PGP PRIVATE KEY BLOCK-----\nprivate-pgp\n-----END PGP PRIVATE KEY BLOCK-----",
    )
    entries = [
        {
            "type": "session",
            "version": 3,
            "id": "synthetic",
            "cwd": "/Users/private-home",
        },
        message("system", "private-system"),
        message("developer", "private-developer"),
        {
            "type": "custom_message",
            "customType": "skill-prompt",
            "details": {"args": "Original request"},
            "content": "private-injected-skill",
        },
        message("user", "Show <script>alert(1)</script> & notes"),
        message("user", clean_text),
        message("user", clean_json),
        message("user", aggregate) | {"id": "deadbeef"},
        message("user", "/Users/private-user/file %2FUsers%2Fprivate-encoded%2Ffile"),
        message("user", "github_pat_" + "A" * 48 + "\nprivate-pat-tail"),
        message(
            "assistant",
            [
                {"type": "thinking", "thinking": "private-reasoning"},
                {"type": "text", "text": "Answer <done> & more"},
                {
                    "type": "toolCall",
                    "id": "private-id",
                    "name": "read",
                    "arguments": {"path": "private-argument"},
                },
            ],
            model="private-model",
        ),
        message(
            "toolResult",
            [{"type": "text", "text": "private-result"}],
            toolName="read",
            toolCallId="private-id",
        ),
        message(
            "assistant",
            [{"type": "text", "text": "Before <think>private-think</think> after"}],
        ),
        message(
            "assistant",
            [{"type": "text", "text": "A <analysis>private-analysis</analysis> B"}],
        ),
        message(
            "assistant",
            [{"type": "text", "text": "Before <thinking>private-unclosed"}],
        ),
        message("user", "<system_prompt>private-prompt</system_prompt>"),
        message(
            "user", '<SYSTEM_PROMPT source="test">\nprivate-uppercase\n</SYSTEM_PROMPT>'
        ),
        message(
            "assistant",
            [{"type": "text", "text": "Before <system_prompt>private-unclosed-prompt"}],
        ),
        message("user", "PASSWORD:\n```\nprivate-open\nprivate-unclosed-tail"),
        message(
            "assistant",
            [
                {"type": "text", "text": "private-prefix\nAuthorization: Bearer "},
                {"type": "text", "text": "private-split-value\nprivate-split-tail"},
            ],
        ),
        message(
            "assistant",
            [
                {"type": "text", "text": "private-adjacent"},
                {"type": "text", "text": "ghp_" + "Z" * 36},
            ],
        ),
        *(
            message(
                "assistant",
                [
                    {
                        "type": "text",
                        "text": f"private-before\n{value}\nprivate-after-{i}",
                    }
                ],
            )
            for i, value in enumerate(credentials)
        ),
        message("user", f"See task-breakdown.md and {public_url}"),
        message("assistant", [{"type": "text", "text": "Final answer"}]),
    ]
    source = sessions / "a.jsonl"
    source.write_text(
        "".join(
            json.dumps(
                entry | {"timestamp": f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}.000Z"}
            )
            + "\n"
            for i, entry in enumerate(entries)
        )
    )
    (sessions / "worker.jsonl").write_text(
        source.read_text()
        .replace("synthetic", "synthetic-worker")
        .replace("Original request", "private-worker")
    )
    command = ["bash", str(script)]
    subprocess.run(command, cwd=tmp_path, check=True)
    output = tmp_path / "docs/ai-sessions"
    pages = {p.name: p.read_text() for p in output.glob("*.html")}
    links = re.compile(r"""href=["']([^"']+\.html)["']""")
    (href,) = links.findall(pages["index.html"])
    assert set(pages) == {"index.html", href.removeprefix("./")}
    transcript = pages[href.removeprefix("./")]
    assert "Original request" in transcript
    assert "Show &lt;script&gt;alert(1)&lt;/script&gt; &amp; notes" in transcript
    assert "Answer &lt;done&gt; &amp; more" in transcript
    assert "Final answer" in transcript
    assert "task-breakdown.md" in transcript
    assert public_url in transcript
    assert clean_text in transcript
    assert clean_json in unescape(transcript)
    visible = re.sub(r"<[^>]*>", " ", transcript)
    tool = re.search(r"\bread\b", visible)
    assert tool and visible.index("Answer &lt;done&gt;") < tool.start()
    raw = "\n".join(pages.values())
    assert "<script" not in unquote(raw).lower()
    decoded = unquote(unescape(raw))
    published = "\n".join((raw, decoded, unquote(decoded))).lower()
    for marker in (
        "private-",
        aggregate.lower(),
        "s" * 43,
        "l" * 24,
        "w" * 24,
        "ab3z" * 16,
        "xy7q" * 16,
        "z" * 36,
        "/users/",
        "github_pat_",
        bearer.lower(),
        basic.lower(),
        "g" * 36,
        "h" * 36,
        "j" * 36,
        "k" * 32,
        "x" * 32,
        key_body.lower(),
        "base64",
    ):
        assert marker not in published
    assert not re.search(r"[a-z0-9+/=_-]{128,}", published)

    source.write_text(
        source.read_text().replace("Final answer", "Unpublished revision")
    )
    manifest.write_text("a deadbeef\nb deadbeef\n")
    second = sessions / "b.jsonl"
    second.write_text('{"type":"session"\n')
    assert subprocess.run(command, check=False, cwd=tmp_path).returncode != 0
    assert {p.name: p.read_text() for p in output.glob("*.html")} == pages

    second.write_text(
        source.read_text()
        .replace("synthetic", "synthetic-b")
        .replace("Original request", "Second request")
    )
    subprocess.run(command, cwd=tmp_path, check=True)
    index = output / "index.html"
    both = links.findall(index.read_text())
    assert href in both
    (second_href,) = set(both) - {href}
    second_page = output / second_href
    assert "Second request" in second_page.read_text()
    assert "Original request" in (output / href).read_text()
    assert "Unpublished revision" in (output / href).read_text()
    for page in output.glob("*.html"):
        assert aggregate not in unquote(unescape(page.read_text()))

    (output / ".gitkeep").touch()
    (output / "note.txt").write_text("Keep this note")
    archive = (output / href).read_bytes()
    source.unlink()
    subprocess.run(command, cwd=tmp_path, check=True)
    assert set(links.findall(index.read_text())) == {href, second_href}
    assert (output / href).read_bytes() == archive
    assert "Second request" in second_page.read_text()

    manifest.write_text("a deadbeef\n")
    subprocess.run(command, cwd=tmp_path, check=True)
    assert not second_page.exists()
    assert links.findall(index.read_text()) == [href]
    assert "Original request" in (output / href).read_text()
    assert (output / ".gitkeep").is_file()
    assert (output / "note.txt").read_text() == "Keep this note"
