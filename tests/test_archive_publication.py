import fcntl
import filecmp
import json
import os
import re
import select
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.fixture
def archive(tmp_path):
    script = Path("scripts/omp-export-sessions.sh")
    (tmp_path / script.parent).mkdir()
    shutil.copyfile(Path(__file__).resolve().parents[1] / script, tmp_path / script)
    manifest = tmp_path / "scripts/public-sessions.txt"
    manifest.write_text("first\n")
    sessions = tmp_path / ".omp-sessions"
    sessions.mkdir()
    for stem in ("first", "second"):
        entry = {
            "type": "message",
            "timestamp": "2026-01-01T00:00:00Z",
            "message": {"role": "user", "content": f"Publish {stem}"},
        }
        (sessions / f"{stem}.jsonl").write_text(json.dumps(entry) + "\n")
    command = ["bash", str(tmp_path / script)]
    subprocess.run(command, cwd=tmp_path, check=True)
    return command, manifest, tmp_path / "docs/ai-sessions"


def test_tracked_archive_refreshes_in_clean_checkout(tmp_path):
    root = Path(__file__).resolve().parents[1]
    script = Path("scripts/omp-export-sessions.sh")
    manifest = Path("scripts/public-sessions.txt")
    archive_dir = Path("docs/ai-sessions")
    tracked = subprocess.check_output(
        ["git", "ls-files", "--", "docs/ai-sessions/*.html"], cwd=root, text=True
    ).splitlines()
    (tmp_path / script.parent).mkdir()
    out = tmp_path / archive_dir
    out.mkdir(parents=True)
    for path in (script, manifest, *tracked):
        shutil.copyfile(root / path, tmp_path / path)

    selected = [
        line.split()[0] + ".html"
        for line in (tmp_path / manifest).read_text().splitlines()
    ]
    index = (out / "index.html").read_text()
    links = re.findall(r"""href=["']([^"']+)["']""", index)
    assert sorted(links) == sorted(selected)
    assert {p.name for p in out.iterdir()} == {"index.html", *selected}

    subprocess.run(["bash", str(script)], cwd=tmp_path, check=True)
    assert not (tmp_path / ".omp-sessions").exists()
    assert {p.name for p in out.iterdir()} == {"index.html", *selected}
    for path in tracked:
        assert filecmp.cmp(root / path, tmp_path / path, shallow=False)


def test_refresh_and_retire_without_sessions_directory(tmp_path, archive):
    command, manifest, out = archive
    page = out / "first.html"
    index = out / "index.html"
    published = page.read_bytes(), index.read_bytes()
    sessions = tmp_path / ".omp-sessions"
    shutil.rmtree(sessions)

    subprocess.run(command, cwd=tmp_path, check=True)
    assert (page.read_bytes(), index.read_bytes()) == published
    assert not sessions.exists()

    manifest.write_text("")
    subprocess.run([*command, "--retire-all"], cwd=tmp_path, check=True)
    assert not page.exists()
    assert "first.html" not in index.read_text()


def test_reviewed_cutoff_and_exclusions_survive_refresh(tmp_path, archive):
    command, manifest, out = archive
    source = tmp_path / ".omp-sessions/first.jsonl"
    original = json.loads(source.read_text())
    source.write_text(
        "".join(
            json.dumps(
                {**original, "id": key, "message": {"role": "user", "content": body}}
            )
            + "\n"
            for key, body in (
                ("abc12345", "Restricted results"),
                ("1234abcd", "Reviewed conclusion"),
                ("feedabcd", "Unreviewed update"),
            )
        )
    )
    manifest.write_text("first @1234abcd abc12345\n")
    subprocess.run(command, cwd=tmp_path, check=True)
    page = out / "first.html"
    published = page.read_text()
    assert "Reviewed conclusion" in published
    assert (
        "Restricted results" not in published and "Unreviewed update" not in published
    )
    for policy in ("first @bbbbbbbb abc12345", "first @1234abcd bbbbbbbb"):
        manifest.write_text(policy + "\n")
        assert subprocess.run(command, cwd=tmp_path, check=False).returncode != 0
        assert page.read_text() == published
    source.unlink()
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode != 0
    assert page.read_text() == published


def test_tool_only_cutoff_stops_before_invalid_json(tmp_path, archive):
    command, manifest, out = archive
    source = tmp_path / ".omp-sessions/first.jsonl"
    cutoff = {
        "type": "message",
        "id": "1234abcd",
        "message": {
            "role": "assistant",
            "content": [{"type": "toolCall", "name": "reviewed_tool"}],
        },
    }
    with source.open("a") as stream:
        stream.write(json.dumps(cutoff) + "\ninvalid JSON\n")
    manifest.write_text("first @1234abcd\n")

    subprocess.run(command, cwd=tmp_path, check=True)
    page = (out / "first.html").read_text()
    assert "Publish first" in page
    assert page.count("<section") == 1
    assert "reviewed_tool" in page


def test_retiring_last_session_requires_empty_manifest_and_flag(tmp_path, archive):
    command, manifest, out = archive
    page = out / "first.html"
    index = out / "index.html"
    published = page.read_bytes(), index.read_bytes()
    (out / ".gitkeep").touch()
    (out / "notes.txt").write_text("Unrelated notes")

    retire = [*command, "--retire-all"]
    assert subprocess.run(retire, cwd=tmp_path, check=False).returncode != 0
    assert (page.read_bytes(), index.read_bytes()) == published

    manifest.write_text("")
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode != 0
    assert (page.read_bytes(), index.read_bytes()) == published

    subprocess.run(retire, cwd=tmp_path, check=True)
    retired = index.read_text()
    assert "AI Session History" in retired
    assert not re.search(r"""href=["'][^"']+\.html["']""", retired)
    assert not page.exists()
    assert (out / ".gitkeep").is_file()
    assert (out / "notes.txt").read_text() == "Unrelated notes"


def test_abandoned_staging_directory_blocks_retirement(tmp_path, archive):
    command, manifest, out = archive
    abandoned = out / "tmpabcdefgh"
    abandoned.mkdir()
    private = abandoned / "private.html"
    private.write_text("<p>synthetic private value</p>")
    notes = out / "notes.txt"
    notes.write_text("Unrelated notes")
    files = [out / "index.html", out / "first.html", notes, private]
    before = {path: path.read_bytes() for path in files}

    manifest.write_text("")
    retire = [*command, "--retire-all"]
    result = subprocess.run(
        retire, cwd=tmp_path, check=False, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert abandoned.name in result.stderr
    assert {path: path.read_bytes() for path in files} == before

    saved = abandoned.rename(tmp_path / "quarantine")
    subprocess.run(retire, cwd=tmp_path, check=True)
    assert not (out / "first.html").exists()
    assert "first.html" not in (out / "index.html").read_text()
    assert notes.read_text() == "Unrelated notes"
    assert (saved / private.name).read_bytes() == before[private]


def test_case_only_replacement_matches_index_on_disk(tmp_path, archive):
    command, manifest, out = archive
    source = tmp_path / ".omp-sessions/first.jsonl"
    entry = json.loads(source.read_text())
    entry["message"]["content"] = "Updated dialogue"
    source.rename(source.with_name("First.jsonl")).write_text(json.dumps(entry) + "\n")
    manifest.write_text("First\n")

    subprocess.run(command, cwd=tmp_path, check=True)
    index = (out / "index.html").read_text()
    links = re.findall(r"""href=["']([^"']+\.html)["']""", index)
    assert links == ["First.html"]
    # A case-insensitive lookup can succeed even when the published spelling is wrong.
    pages = {p.name for p in out.iterdir() if p.suffix == ".html"}
    assert pages == {"index.html", *links}
    assert "Updated dialogue" in (out / links[0]).read_text()


@pytest.mark.parametrize("truncate", [True, False])
def test_missing_source_never_reuses_a_damaged_page(tmp_path, archive, truncate):
    command, _, out = archive
    page = out / "first.html"
    clean = page.read_text()
    (tmp_path / ".omp-sessions/first.jsonl").unlink()
    page.write_text(
        clean.split("<section")[0]
        if truncate
        else clean.replace("Publish first", "Edited")
    )
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode != 0


def test_previous_export_requires_source_to_republish(tmp_path, archive):
    command, _, out = archive
    page = out / "first.html"
    index = out / "index.html"
    before = index.read_bytes()
    current = "<!-- clara-payables: public session export v7 -->"
    previous = "<!-- clara-payables: public session export v6 -->"
    clean = page.read_text()
    assert current in clean
    page.write_text(clean.replace(current, previous) + "<p>synthetic private value</p>")

    source = tmp_path / ".omp-sessions/first.jsonl"
    saved = source.rename(tmp_path / "first.jsonl")
    assert subprocess.run(command, cwd=tmp_path, check=False).returncode != 0
    assert index.read_bytes() == before

    saved.rename(source)
    subprocess.run(command, cwd=tmp_path, check=True)
    assert page.read_text() == clean


def test_legacy_orphan_blocks_publication(tmp_path, archive):
    command, manifest, out = archive
    (out / "orphan.html").write_text('<script id="session-data">e30=</script>')
    (out / "notes.html").write_text("Unrelated notes")
    before = {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()}
    manifest.write_text("second\n")
    result = subprocess.run(
        command, check=False, cwd=tmp_path, capture_output=True, text=True
    )
    assert result.returncode != 0
    assert "legacy" in result.stderr.lower()
    assert {p.name: p.read_bytes() for p in out.iterdir() if p.is_file()} == before


def test_overlapping_exports_publish_current_manifest(tmp_path, archive):
    command, manifest, out = archive
    # Observe both lock attempts before changing the manifest; leave flock untouched.
    (tmp_path / "sitecustomize.py").write_text(
        "import sys\n"
        "def observe(event, args):\n"
        "    if event == 'fcntl.flock': print('locking', flush=True)\n"
        "sys.addaudithook(observe)\n"
    )
    workers = []
    try:
        with open(command[1]) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            for _ in range(2):
                worker = subprocess.Popen(
                    command,
                    cwd=tmp_path,
                    env={**os.environ, "PYTHONPATH": str(tmp_path)},
                    stdout=subprocess.PIPE,
                )
                workers.append(worker)
                assert select.select([worker.stdout], [], [], 5)[0]
                assert worker.stdout.readline() == b"locking\n"
            manifest.write_text("second\n")
        for worker in workers:
            assert worker.wait(timeout=5) == 0
    finally:
        for worker in workers:
            worker.kill()
            worker.wait()
            worker.stdout.close()

    index = (out / "index.html").read_text()
    links = re.findall(r"""href=["']([^"']+\.html)["']""", index)
    assert links == ["second.html"]
    assert "Publish second" in (out / links[0]).read_text()
    assert not (out / "first.html").exists()
