import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { changedFiles, classify } from './classify-risk.mjs';

const file = (path, lines = 1) => ({ path, lines });

function check(changes, risk, complexity, route, options) {
  const result = classify(changes, options);
  assert.deepEqual([result.risk, result.complexity, result.route], [risk, complexity, route], JSON.stringify(changes));
}

test('each file reports its tier and rule, and the highest tier decides the PR', () => {
  const expected = {
    'README.md': 'R0 documentation', 'docs/SECURITY.md': 'R0 documentation', 'scripts/mac-runner/README.md': 'R0 documentation',
    'payables/static/approvals.css': 'R1 styling',
    'payables/search.py': 'R3 application', 'payables/static/dashboard.js': 'R3 application',
    'payables/templates/workspace.html': 'R3 application',
    'tests/test_layout.py': 'R3 tests',
    'sql/001_workspace.sql': 'R3 database', 'fixtures/provider_calendar.csv': 'R3 database', 'scripts/recover.sql': 'R3 governance',
    '.github/workflows/application-ci.yml': 'R3 governance', '.github/notes.md': 'R3 governance', '.headgate.yml': 'R3 governance',
    '.omp/rules/payables-invariants.md': 'R3 governance', '.env.local': 'R3 governance', 'scripts/verify.sh': 'R3 governance',
    'pyproject.toml': 'R3 governance', 'uv.lock': 'R3 governance',
    'docs/AGENTS.md': 'R3 agent-instructions', 'CLAUDE.md': 'R3 agent-instructions', 'docs/CODEOWNERS': 'R3 agent-instructions',
    'AGENTS.override.md': 'R3 agent-instructions', 'payables/AGENTS.override.md': 'R3 agent-instructions',
    'docs/CLAUDE.local.md': 'R3 agent-instructions', 'artifacts/current-mvp/prd.md': 'R0 documentation',
    'NOTES.md': 'R3 unlisted', 'payables/prompt.md': 'R3 application',
    'web/new.ts': 'R3 unlisted', 'Dockerfile': 'R3 unlisted', 'package.json': 'R3 unlisted',
  };
  const { risk, files } = classify(Object.keys(expected).map(path => file(path)));
  assert.equal(risk, 'R3');
  assert.deepEqual(Object.fromEntries(files.map(f => [f.path, `${f.tier} ${f.rule}`])), expected);
  check([file('README.md')], 'R0', 'trivial', 'trivial');
  check([file('README.md'), file('payables/static/app.css')], 'R1', 'trivial', 'trivial');
});

test('a public session refresh is documentation and still counts towards total review size', () => {
  const page = 'docs/ai-sessions/2026-12-23T03-50-19-333Z_01a2a105-75c5-70c5-8a0f-508caad8b2f4.html';
  const manifest = 'scripts/public-sessions.txt';
  const index = 'docs/ai-sessions/index.html';
  // Same paths and numstat as #46. The transcript is prose, not 944 implementation lines.
  const refresh = [file('README.md', 85), file(page, 944), file(manifest, 2)];
  check(refresh, 'R0', 'fast-standard', 'fast-standard');
  check([file(page), file(manifest), file(index)], 'R0', 'trivial', 'trivial');
  check(refresh, 'R0', 'fast-standard', 'standard', { audit: true });
  check(refresh, 'R3', 'fast-standard', 'complex', { labels: ['risk-override:R3'] });
  check([file('tests/test_funnel.py'), ...refresh], 'R2', 'fast-standard', 'fast-standard');
  for (const path of [page, manifest, index]) {
    assert.equal(classify([{ ...file(path, 0), binary: true }]).risk, 'R3');
  }
  for (const path of ['scripts/omp-export-sessions.sh', 'scripts/public-sessions.txt.sh',
    'docs/ai-sessions/other.html', 'docs/ai-sessions/sub/index.html', page + '.js',
    page.replace('docs/ai-sessions/', 'docs/'), '.github/scripts/classify-risk.mjs', 'payables/dispatch.py']) {
    check([...refresh, file(path)], 'R3', 'fast-standard', 'complex', { labels: ['risk-override:R0'] });
  }
});

test('only exact approved paths get R2 and retain the audit and override floors', () => {
  for (const path of ['tests/test_adoption.py', 'tests/test_funnel.py', 'payables/templates/pilot.html']) {
    const changes = [file(path)];
    assert.deepEqual(classify(changes).files, [{ path, tier: 'R2', rule: 'approved-r2' }]);
    check(changes, 'R2', 'trivial', 'fast-standard', { labels: ['risk-override:R1'] });
    check(changes, 'R2', 'trivial', 'standard', { audit: true });
    check(changes, 'R2', 'trivial', 'standard', { unresolved: true });
    check(changes, 'R3', 'trivial', 'complex', { labels: ['risk-override:R3'] });
    check([{ ...file(path, 0), binary: true }], 'R3', 'trivial', 'complex');
  }
  check([file('payables/templates/pilot.html', 150)], 'R2', 'standard', 'standard');
  check([file('payables/templates/pilot.html', 1000)], 'R2', 'complex', 'complex');
});

test('financial tests, implementation and lookalikes keep a mixed PR at R3', () => {
  for (const path of ['tests/test_economics.py', 'tests/test_ledger.py', 'payables/funnel.py',
    'tests/sub/test_adoption.py', 'tests/test_funnel_extra.py', 'payables/templates/Pilot.html']) {
    check([file('tests/test_funnel.py'), file(path)], 'R3', 'trivial', 'complex', { labels: ['risk-override:R2'] });
  }
});

test('unapproved source and tests, governance and unknown files need both reviewers however small', () => {
  for (const path of ['payables/dispatch.py', 'payables/new_module.py', 'tests/test_layout.py', 'sql/099_new.sql',
    '.github/workflows/application-ci.yml', 'scripts/headgate-cli-review.js', 'unknown.txt']) {
    check([file('README.md'), file(path, 0)], 'R3', 'trivial', 'complex', { labels: ['risk-override:R0'] });
  }
});

test('implementation scope, not risk, determines complexity', () => {
  for (const [lines, complexity] of [
    [49, 'trivial'], [50, 'fast-standard'], [149, 'fast-standard'], [150, 'standard'], [999, 'standard'], [1000, 'complex'],
  ]) {
    check([file('ui/styles.css', lines)], 'R1', complexity, complexity === 'trivial' ? 'trivial' : 'fast-standard');
    check([file('ui/styles.css', lines)], 'R2', complexity, complexity === 'trivial' ? 'fast-standard' : complexity,
      { labels: ['risk-override:R2'] });
    check([file('payables/ledger.py', lines)], 'R3', complexity, 'complex');
  }
  for (const [files, complexity] of [
    [2, 'trivial'], [3, 'fast-standard'], [4, 'fast-standard'], [5, 'standard'], [14, 'standard'], [15, 'complex'],
  ]) check(Array.from({ length: files }, (_, i) => file(`payables/part${i}.py`)), 'R3', complexity, 'complex');
  check([file('README.md', 399)], 'R0', 'trivial', 'trivial');
  check([file('README.md', 400)], 'R0', 'fast-standard', 'fast-standard');
  check([file('uv.lock', 2000), file('tests/test_ledger.py', 1000)], 'R3', 'fast-standard', 'complex');
  check([file('.github/notes.md', 150)], 'R3', 'trivial', 'complex');
  check([file('package-lock.json', 1000)], 'R3', 'fast-standard', 'complex');
});

test('audit, findings and overrides raise the route, never the measured complexity', () => {
  const docs = [file('README.md')];
  check(docs, 'R0', 'trivial', 'standard', { audit: true });
  check(docs, 'R0', 'trivial', 'standard', { unresolved: true });
  check(docs, 'R1', 'trivial', 'trivial', { labels: ['risk-override:R1', 'risk-override:R30'] });
  check(docs, 'R2', 'trivial', 'fast-standard', { labels: ['risk-override:R2', 'risk-override:R0'] });
  check(docs, 'R3', 'trivial', 'complex', { labels: ['risk-override:R1', 'risk-override:R3', 'risk-override:R2'] });
  check([file('payables/app.py')], 'R3', 'trivial', 'complex', { audit: true, unresolved: true });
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

test('real Git diff classifies both sides of a rename and reads spaced names and legacy encodings', t => {
  const snapshot = repository(t);
  mkdirSync('payables');
  writeFileSync('payables/pay.py', 'one\ntwo\n');
  const base = snapshot();
  assert.throws(() => changedFiles(base, base), /manifest/);
  renameSync('payables/pay.py', 'plain text.md');
  const head = snapshot(base);
  const changes = changedFiles(base, head);
  assert.deepEqual(changes, [file('payables/pay.py', 2), file('plain text.md', 2)]);
  check(changes, 'R3', 'trivial', 'complex');
  writeFileSync('legacy.csv', 'preço\n', 'latin1');
  const legacy = snapshot(head);
  assert.deepEqual(changedFiles(head, legacy), [file('legacy.csv')]);
  writeFileSync('line\nbreak.md', 'x');
  assert.throws(() => changedFiles(head, snapshot(legacy)), /path/);
});

test('binary content requires both reviewers whatever its extension', t => {
  const snapshot = repository(t);
  writeFileSync('app.css', 'body { margin: 0; }\n');
  const base = snapshot();
  writeFileSync('app.css', 'body { margin: 1px; }\n');
  writeFileSync('notes.md', '/*\0*/\n');
  const changes = changedFiles(base, snapshot(base));
  assert.deepEqual(changes, [file('app.css', 2), { path: 'notes.md', lines: 0, binary: true }]);
  check(changes, 'R3', 'trivial', 'complex', { labels: ['risk-override:R1'] });
});
