import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';

test('CI keeps tracked checks and application options but only full runs both e2e hooks', t => {
  const cwd = mkdtempSync(join(tmpdir(), 'clara-verify-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  for (const dir of ['scripts', '.venv/bin', 'payables/static', 'tests', 'backend/tests']) {
    mkdirSync(join(cwd, dir), { recursive: true });
  }
  copyFileSync(new URL('../../scripts/verify.sh', import.meta.url), join(cwd, 'scripts/verify.sh'));
  writeFileSync(join(cwd, 'tests/test_app.py'), '');
  writeFileSync(join(cwd, 'backend/tests/test_example.py'), '');
  writeFileSync(join(cwd, 'package.json'), JSON.stringify({ scripts: { test: 'unit', 'test:e2e': 'browser' } }));
  const js = join(cwd, 'payables/static/example.js');
  writeFileSync(js, '');
  function command(path, body) {
    writeFileSync(join(cwd, path), `#!/bin/sh\n${body}\n`, { mode: 0o755 });
  }
  command('.venv/bin/git', `[ "$1 $2 $3" = 'ls-files -z --' ] && printf 'payables/static/example.js\\0'`);
  command('.venv/bin/ruff', 'exit 0');
  command('.venv/bin/pytest', 'echo "pytest $PYTEST_ADDOPTS"');
  command('.venv/bin/bun', 'echo "$*"; if [ "$2" = "$FAIL" ]; then exit 17; fi');
  command('scripts/verify-e2e.sh', 'echo verify-e2e; if [ "$FAIL" = verify-e2e ]; then exit 18; fi');

  const opts = '--junitxml=app.xml --ignore=tests/e2e';
  function run(mode, fail = '') {
    return spawnSync('bash', ['scripts/verify.sh', mode], { cwd, encoding: 'utf8', env: {
      PATH: `${cwd}/.venv/bin:${process.env.PATH}`, PYTEST_ADDOPTS: '-x', PAYABLES_PYTEST_ADDOPTS: opts, FAIL: fail,
    } });
  }
  const common = [`pytest -x ${opts}`, 'run test'];
  for (const [mode, expected] of [
    ['--ci', [...common, 'pytest -x']],
    ['--full', [...common, 'run test:e2e', 'pytest -x', 'verify-e2e']],
  ]) {
    const result = run(mode);
    assert.equal(result.status, 0, result.stderr);
    assert.deepEqual(result.stdout.split('\n').filter(line => /^(pytest |run |verify-e2e)/.test(line)), expected);
  }
  assert.equal(run('--full', 'test:e2e').status, 17);
  assert.equal(run('--full', 'verify-e2e').status, 18);
  writeFileSync(js, 'parseFloat(amount);');
  const invalid = run('--ci');
  assert.notEqual(invalid.status, 0);
  assert.match(invalid.stderr, /FAIL financial invariants/);
});
