import os
import subprocess

import pytest

from tests import test_archive_publication

archive = test_archive_publication.archive


@pytest.mark.parametrize("failure", ["page", "index", "interrupt", "retirement"])
def test_publication_failure_restores_archive(tmp_path, archive, failure):
    command, manifest, out = archive
    manifest.write_text("first\nsecond\n")
    subprocess.run(command, cwd=tmp_path, check=True)
    before = {p.name: p.read_bytes() for p in out.iterdir()}

    sessions = tmp_path / ".omp-sessions"
    original = (sessions / "first.jsonl").read_text()
    for stem in ("first", "third", "fourth"):
        (sessions / f"{stem}.jsonl").write_text(
            original.replace("Publish first", f"Updated {stem}")
        )
    manifest.write_text("first\nthird\nfourth\n")

    # Fail the second new page regardless of publish order, then allow rollback.
    (tmp_path / "sitecustomize.py").write_text(
        """import os
import sys
from pathlib import Path

out = Path.cwd() / 'docs/ai-sessions'
new_pages = {out / 'third.html', out / 'fourth.html'}
failure = os.environ.get('FAIL_AT')

def inject(event, args):
    global failure
    if event != 'os.rename' or not failure:
        return
    src, dst = (Path(arg).absolute() for arg in args[:2])
    if dst in new_pages:
        new_pages.remove(dst)
        if new_pages:
            return
        phase = 'page'
    elif dst == out / 'index.html':
        phase = 'interrupt' if failure == 'interrupt' else 'index'
    elif src == out / 'second.html':
        phase = 'retirement'
    else:
        return
    if phase == failure:
        failure = None
        print('injected', phase, file=sys.stderr)
        if phase == 'interrupt':
            raise KeyboardInterrupt
        raise OSError('synthetic publication failure')

sys.addaudithook(inject)
"""
    )
    result = subprocess.run(
        command,
        check=False,
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path), "FAIL_AT": failure},
        capture_output=True,
        text=True,
    )
    assert f"injected {failure}" in result.stderr
    assert result.returncode != 0
    assert {p.name: p.read_bytes() for p in out.iterdir()} == before

    subprocess.run(command, cwd=tmp_path, check=True)
    index = (out / "index.html").read_text()
    assert not (out / "second.html").exists()
    assert "second.html" not in index
    for stem in ("first", "third", "fourth"):
        assert f"{stem}.html" in index
        assert f"Updated {stem}" in (out / f"{stem}.html").read_text()
