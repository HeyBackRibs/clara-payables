import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const selector = fileURLToPath(new URL('./application-ci.mjs', import.meta.url));
const smoke = { application: 'smoke', web: false, mobile: 'none' };
const mobileClient = { application: 'smoke', web: false, mobile: 'mobile' };
const mobileApi = { application: 'backend', web: false, mobile: 'mobile' };
const web = { application: 'backend', web: true, mobile: 'none' };
const handoff = { application: 'backend', web: true, mobile: 'handoff' };
const full = { application: 'full', web: true, mobile: 'mobile' };

function repository(t) {
  const cwd = mkdtempSync(join(tmpdir(), 'clara-ci-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const env = { PATH: process.env.PATH, HOME: cwd, GIT_CONFIG_NOSYSTEM: '1' };
  const git = (...args) => execFileSync('git', args, { cwd, env, encoding: 'utf8' }).trim();
  git('init', '--quiet');

  function snapshot(parent, ...paths) {
    for (const path of paths) {
      const file = join(cwd, path);
      mkdirSync(dirname(file), { recursive: true });
      writeFileSync(file, `${path}\n`);
    }
    git('add', '--all');
    return git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
      'commit-tree', git('write-tree'), '-m', 'snapshot', ...(parent ? ['-p', parent] : []));
  }

  function check(base, head, expected, event = 'pull_request', message) {
    const plan = JSON.parse(execFileSync(process.execPath, [selector], {
      cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'],
      env: { ...env, GITHUB_EVENT_NAME: event, BASE_SHA: base, HEAD_SHA: head },
    }));
    assert.deepEqual(plan, expected, message);
  }
  return { cwd, git, snapshot, check };
}

for (const [name, expected, paths] of [
  ['documentation', smoke, ['README.md', 'docs/demo notes.md', 'artifacts/demo/report.html',
    'docs/guide.pdf', 'scripts/public-sessions.txt',
    'docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html']],
  ['mobile client', mobileClient, ['mobile/src/App.tsx', 'tests/e2e/mobile_export.py']],
  ['mobile API', mobileApi, ['payables/mobile.py', 'payables/mobile_launcher.py',
    'tests/test_mobile_login.py', 'tests/batches/test_mobile_batches.py', 'tests/mobile_helpers.py']],
  ['web', web, ['payables/static/capture.js', 'payables/static/approvals.css',
    'payables/static/sample-boleto.xml', 'payables/templates/capture.html', 'tests/e2e/test_capture.py']],
  ['web handoff', handoff, ['payables/templates/login.html',
    'payables/templates/workspace.html', 'payables/templates/weekly.html', 'payables/templates/batch.html',
    'payables/static/app.css', 'payables/static/tokens.css', 'payables/static/dashboard.js',
    'payables/static/weekly.css', 'payables/static/batch.js', 'tests/e2e/test_batches.py']],
  ['shared or unrecognized', full, ['payables/app.py', 'sql/schema.sql', 'docs/build.py',
    'other.md', 'tests/e2e/conftest.py', '.github/workflows/application-ci.yml', 'pyproject.toml',
    'fixtures/provider_calendar.csv', 'scripts/verify.sh', 'mobile/migration.sql', 'docs/injected\nREADME.md']],
]) {
  test(`${name} paths select exactly the required suites`, t => {
    const { snapshot, check } = repository(t);
    let base = snapshot();
    for (const path of paths) {
      const head = snapshot(base, path);
      check(base, head, expected, 'pull_request', path);
      base = head;
    }
  });
}

test('mixed web and mobile changes run the full plan', t => {
  const { snapshot, check } = repository(t);
  const base = snapshot();
  const mixed = snapshot(base, 'README.md', 'mobile/App.tsx', 'payables/templates/login.html');
  check(base, mixed, full);
  const more = snapshot(mixed, 'payables/mobile.py', 'tests/e2e/mobile_export.py');
  check(mixed, more, mobileApi);
  check(base, more, full);
  check(more, snapshot(more, 'docs/notes.md', 'unknown.file'), full);
});

test('PR changes span all commits but exclude changes on the advanced base branch', t => {
  const { git, snapshot, check } = repository(t);
  const fork = snapshot();
  const head = snapshot(snapshot(fork, 'mobile/App.tsx'), 'README.md');
  git('read-tree', '--reset', '-u', fork);
  const base = snapshot(fork, 'payables/app.py');
  check(base, head, mobileClient);
});

test('both rename endpoints and deleted files contribute to selection', t => {
  const { cwd, snapshot, check } = repository(t);
  const base = snapshot(null, 'payables/mobile.py', 'payables/templates/capture.html');
  renameSync(join(cwd, 'payables/mobile.py'), join(cwd, 'README.md'));
  const moved = snapshot(base);
  check(base, moved, mobileApi);
  renameSync(join(cwd, 'README.md'), join(cwd, 'payables/templates/login.html'));
  const renamed = snapshot(moved);
  check(moved, renamed, handoff);
  rmSync(join(cwd, 'payables/templates/capture.html'));
  check(renamed, snapshot(renamed), web);
});

test('push, missing or invalid refs, failed Git diff and empty changes run every suite', t => {
  const { snapshot, check } = repository(t);
  const base = snapshot();
  const head = snapshot(base, 'README.md');
  check(base, head, full, 'push');
  check(undefined, head, full);
  check(base, undefined, full);
  check(base, head.slice(0, 12), full);
  check('a'.repeat(40), head, full);
  check(head, snapshot(head), full);
});
