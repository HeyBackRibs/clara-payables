import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { changedFiles, classify } from './classify-risk.mjs';

const file = (path, lines = 1) => ({ path, lines });

function check(changes, risk, complexity, options) {
  const result = classify(changes, options);
  assert.deepEqual([result.risk, result.complexity], [risk, complexity], JSON.stringify(changes));
  assert.ok(result.reasons.some(reason => reason.startsWith('risk:')));
  assert.ok(result.reasons.some(reason => reason.startsWith('complexity:')));
}

test('ordinary documentation, UI, tests, data and cross-component changes', () => {
  check([file('README.md'), file('docs/payment-rails.md'), file('artifacts/current-mvp/prd.md')], 'R0', 'trivial');
  check([file('payables/static/tokens.css'), file('payables/templates/workspace.html')], 'R1', 'trivial');
  check([file('tests/test_layout.py'), file('src/button.test.js')], 'R1', 'trivial');
  check([file('data/requests.csv')], 'R2', 'standard');
  check([file('tests/fixtures/example.json')], 'R2', 'standard');
  check([file('web/index.html'), file('api/search.js')], 'R2', 'complex');
  check([file('web/index.html'), file('data/requests.csv')], 'R2', 'complex');
});

test('protected files require human review even in mixed or tiny changes', () => {
  for (const path of [
    'payables/app.py', 'payables/seed.py', 'payables/db.py', 'payables/history.py', 'payables/lib/new.py',
    'sql/001_workspace.sql', 'custom/view.sql', 'migrations/001.py', 'fixtures/provider_calendar.csv',
    'fixtures/rejections.csv', 'fixtures/users.csv', 'tests/test_history.py', 'tests/test_seed.py', 'tests/test_schema.py',
    'tests/conftest.py', 'tests/test_auth.py', 'tests/test_fees.py', 'tests/fixtures/bills.csv',
    'src/BRLFormatter.ts', 'lib/centavos.js', 'lib/fine.js', 'lib/interest.ts', 'lib/amount.js',
    'providers/registry.ts', 'lib/cut-off.js', 'lib/rails.ts', 'lib/idempotency.js', 'lib/ledger.js',
    'lib/reconciliation.ts', 'lib/transfer.js', 'lib/runBatch.js', 'lib/limits.ts', 'lib/scheduling.js',
    'lib/rollback.js', 'config/feature_flags.yaml', 'src/execute.ts', 'tests/test_utility_bill.py',
    'payables/templates/login.html', 'web/ApprovalDialog.jsx', 'web/OTPInput.tsx', 'web/PaymentForm.tsx',
    'web/PayNow.vue', 'web/BoletoUpload.vue', 'web/PixForm.tsx', 'src/auth/tokens.css', '.env.local',
    'docs/SECURITY.md', 'auth/session.js', 'secrets.yaml', '.github/workflows/check.yml', '.github/notes.md',
    '.omp/AGENTS.md', 'docs/HeadGate.md', '.headgate.yml', 'scripts/verify.sh', 'pyproject.toml', 'uv.lock',
    'requirements-dev.txt', 'package-lock.json', 'package.json', 'pnpm-lock.yaml', 'docs/CODEOWNERS',
    'AGENTS.md', 'policy.md', 'docs/governance.md',
  ]) {
    check([file('README.md'), file(path, 0)], 'R3', 'complex', { labels: ['risk-override:R0'] });
  }
});

test('implementation thresholds exclude editorial and test lines, total thresholds do not', () => {
  for (const [lines, risk, complexity] of [
    [149, 'R1', 'trivial'], [150, 'R1', 'fast-standard'], [799, 'R1', 'fast-standard'],
    [800, 'R2', 'standard'], [999, 'R2', 'standard'], [1000, 'R2', 'complex'],
  ]) check([file('ui/styles.css', lines)], risk, complexity);
  for (const [files, risk, complexity] of [
    [4, 'R1', 'trivial'], [5, 'R1', 'fast-standard'], [10, 'R1', 'fast-standard'], [11, 'R2', 'standard'],
  ]) check(Array.from({ length: files }, (_, i) => file(`src/color${i}.js`)), risk, complexity);
  check([file('README.md', 399)], 'R0', 'trivial');
  check([file('README.md', 400)], 'R0', 'fast-standard');
  check([file('README.md', 1000), file('tests/test_layout.py', 1000)], 'R1', 'fast-standard');
});

test('audit, findings and overrides only raise review floors', () => {
  const docs = [file('README.md')];
  check(docs, 'R0', 'standard', { audit: true });
  check(docs, 'R0', 'standard', { unresolved: true });
  check(docs, 'R1', 'trivial', { labels: ['risk-override:R1', 'risk-override:R30'] });
  check(docs, 'R2', 'standard', { labels: ['risk-override:R2', 'risk-override:R0'] });
  check(docs, 'R3', 'complex', { labels: ['risk-override:R1', 'risk-override:R3', 'risk-override:R2'] });
  check([file('data/requests.csv')], 'R2', 'standard', { labels: ['risk-override:R1'] });
  check([file('src/payment.js')], 'R3', 'complex', { audit: true, unresolved: true });
});

test('invalid manifests and non-SHA revisions fail closed', () => {
  assert.throws(() => classify([]), /manifest/);
  for (const path of ['', '/etc/file', '../x', 'dir//x', './x', 'a\nb', 'a\tb', 'a\0b', 'a\\b', 'a\u202eb']) {
    assert.throws(() => classify([file(path)]), /path/);
  }
  for (const count of [-1, 0.5, NaN, '0', Number.MAX_SAFE_INTEGER + 1]) {
    assert.throws(() => classify([file('x', count)]), /line count/);
  }
  const sha = 'a'.repeat(40);
  for (const value of ['HEAD', '--all', sha.slice(1), sha + '0', sha + '\n', 'z'.repeat(40)]) {
    assert.throws(() => changedFiles(value, sha), /SHA/);
    assert.throws(() => changedFiles(sha, value), /SHA/);
  }
});

function repository(t) {
  const cwd = process.cwd();
  const dir = mkdtempSync(join(tmpdir(), 'clara-risk-'));
  t.after(() => {
    process.chdir(cwd);
    rmSync(dir, { recursive: true, force: true });
  });
  process.chdir(dir);
  const env = { PATH: process.env.PATH, HOME: dir, GIT_CONFIG_NOSYSTEM: '1' };
  const git = (...args) => execFileSync('git', args, { encoding: 'utf8', env }).trim();
  git('init', '--quiet');
  return function snapshot(parent) {
    git('add', '--all');
    return git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
      'commit-tree', git('write-tree'), '-m', 'snapshot', ...(parent ? ['-p', parent] : []));
  };
}

test('real Git diff retains deleted critical paths and spaced names', t => {
  const snapshot = repository(t);
  writeFileSync('payments.js', 'one\ntwo\n');
  const base = snapshot();
  assert.throws(() => changedFiles(base, base), /manifest/);
  renameSync('payments.js', 'plain text.md');
  const head = snapshot(base);
  const changes = changedFiles(base, head);
  assert.deepEqual(changes, [file('payments.js', 2), file('plain text.md', 2)]);
  check(changes, 'R3', 'complex');
  writeFileSync('line\nbreak.md', 'x');
  assert.throws(() => changedFiles(base, snapshot(head)), /path/);
});

test('Git binary markers require human review in mixed changes and on both sides of a rename', t => {
  const snapshot = repository(t);
  mkdirSync('payables/static', { recursive: true });
  const css = 'payables/static/layout.css';
  const js = 'payables/static/layout.js';
  writeFileSync(css, 'body { margin: 0; }\n');
  const base = snapshot();
  writeFileSync(css, 'body { margin: 1px; }\n');
  writeFileSync(js, '/*\0*/\ndocument.body.hidden = true;\n');
  const head = snapshot(base);
  const changes = changedFiles(base, head);
  const binary = { path: js, lines: 0, binary: true };
  assert.deepEqual(changes, [file(css, 2), binary]);
  check(changes, 'R3', 'complex', { labels: ['risk-override:R1'] });

  renameSync(js, 'notes.md');
  const renamed = changedFiles(head, snapshot(head));
  assert.deepEqual(renamed, [{ ...binary, path: 'notes.md' }, binary]);
  for (const change of renamed) check([change], 'R3', 'complex');
});
