import json
import re
import shutil
import subprocess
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
    sessions = tmp_path / ".omp-sessions"
    sessions.mkdir()
    key_type = "PRIVATE KEY"
    key_body = "U3ludGhldGljS2V5"
    credentials = (
        f"Authorization: Bearer private-bearer-{'B' * 24}\n"
        "password=private-password-012345\n"
        f"-----BEGIN {key_type}-----\n{key_body}\n-----END {key_type}-----"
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
        message(
            "user",
            "Show <script>alert(1)</script> & notes /Users/private-user/file "
            "%2FUsers%2Fprivate-encoded%2Ffile github_pat_" + "A" * 48,
        ),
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
        message(
            "assistant", [{"type": "text", "text": credentials + "\nFinal answer"}]
        ),
    ]
    source = sessions / "a.jsonl"
    source.write_text(
        "".join(
            json.dumps(entry | {"timestamp": f"2026-01-01T00:00:{i:02d}.000Z"}) + "\n"
            for i, entry in enumerate(entries)
        )
    )
    command = ["bash", str(script)]
    subprocess.run(command, cwd=tmp_path, check=True)
    output = tmp_path / "docs/ai-sessions"
    pages = {p.name: p.read_text() for p in output.glob("*.html")}
    links = re.compile(r"""href=["']([^"']+\.html)["']""")
    (href,) = links.findall(pages["index.html"])
    transcript = pages[href.removeprefix("./")]
    assert "Original request" in transcript
    assert "Show &lt;script&gt;alert(1)&lt;/script&gt; &amp; notes" in transcript
    assert "Answer &lt;done&gt; &amp; more" in transcript
    assert "Final answer" in transcript
    assert re.search(r"\bread\b", re.sub(r"<[^>]*>", " ", transcript))
    published = unquote("\n".join(pages.values())).lower()
    for marker in (
        "private-",
        "/users/",
        "github_pat_",
        key_body.lower(),
        "<script",
        "base64",
    ):
        assert marker not in published
    assert not re.search(r"[a-z0-9+/=_-]{128,}", published)

    source.write_text(
        source.read_text().replace("Final answer", "Unpublished revision")
    )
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

    (output / ".gitkeep").touch()
    (output / "note.txt").write_text("Keep this note")
    second.unlink()
    subprocess.run(command, cwd=tmp_path, check=True)
    assert not second_page.exists()
    assert links.findall(index.read_text()) == [href]
    assert "Original request" in (output / href).read_text()
    assert (output / ".gitkeep").is_file()
    assert (output / "note.txt").read_text() == "Keep this note"
