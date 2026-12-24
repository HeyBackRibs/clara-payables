import fcntl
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
