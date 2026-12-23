import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { replayTargets, snapshot } from './replay-targets.mjs';
import { receipt, stampReview } from './review-evidence.mjs';

const repo = 'HeyBackRibs/clara-payables';
const app = { type: 'Bot', login: 'headgate-code-reviewer[bot]' };
const writer = { type: 'User', login: 'alice' };

// Only GitHub and the model boundary are simulated. Use a real clone and pinned gate.
function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'gate-run-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const file = name => join(root, name);
  const env = {
    PATH: `${root}:${process.env.PATH}`, HOME: root, GIT_CONFIG_NOSYSTEM: '1',
    RUNNER_TEMP: file('temp'), GITHUB_WORKSPACE: root, GITHUB_REPOSITORY: repo,
    HEADGATE_RUNTIME: process.env.HEADGATE_RUNTIME, GITHUB_RUN_ID: '123', PR_NUMBER: '1',
    GITHUB_OUTPUT: file('outputs'), GITHUB_STEP_SUMMARY: file('summary'),
    GH_TOKEN: 'workflow', APP_TOKEN: 'app', GITHUB_EVENT_NAME: 'pull_request_target', REVIEW_MODE: 'gate-replay',
  };
  const git = (...args) => execFileSync('git', args, { cwd: root, env, encoding: 'utf8' }).trim();
  git('init', '-q', '-b', 'main');
  git('config', 'user.name', 'fixture');
  git('config', 'user.email', 'fixture@example.test');
  for (const name of ['scripts/mac-runner', '.github']) mkdirSync(file(name), { recursive: true });
  writeFileSync(file('.headgate.yml'), 'auto-approval:\n  enabled: true\n  auto-merge:\n    enabled: false\n  human-review:\n    tiers: [R3]\n');
  writeFileSync(file('.github/version'), '1');
  writeFileSync(file('scripts/headgate-cli-review.js'), '');
  writeFileSync(file('scripts/mac-runner/setup-ai-clis.sh'), 'exit 0\n');
  function revision(paths, parent) {
    git('add', '--', ...paths);
    return git('commit-tree', git('write-tree'), '-m', 'fixture', ...(parent ? ['-p', parent] : []));
  }
  const base = revision(['.github', 'scripts', '.headgate.yml']);
  writeFileSync(file('README.md'), 'main advanced');
  const main = revision(['README.md'], base);
  git('update-ref', 'refs/heads/main', main);
  git('update-ref', 'refs/remotes/origin/main', main);
  git('read-tree', base);
  writeFileSync(file('style.css'), 'p { color: red; }');
  const head = revision(['style.css'], base);
  git('update-ref', 'refs/heads/topic', head);
  const pr = { number: 1, user: writer, state: 'open', draft: false, base: { sha: base, ref: 'main' },
    head: { sha: head, repo: { full_name: repo }, ref: 'topic' }, labels: [{ name: 'risk:R1' }] };
  const policy = git('rev-parse', 'HEAD:.headgate.yml', 'HEAD:.github', 'HEAD:scripts/headgate-cli-review.js',
    'HEAD:scripts/mac-runner').split('\n');
  const ledger = Buffer.from(JSON.stringify({ schema_version: 1, repository: repo, pr_number: 1, head_sha: head, findings: [] })).toString('base64');
  const block = JSON.stringify({ pr: 1, head_sha: head, reconciliation_failed: false, entries: [] });
  const body = stampReview(`## Verdict: Ship It\n\n\`\`\`json-reconciliation\n${block}\n\`\`\`\n\n<!-- headgate-findings-ledger:base64:${ledger} -->`,
    receipt({ risk: 'R1', complexity: 'trivial', policy }));
  const approval = { id: 123, user: app, submitted_at: '2026-12-10T10:00:00Z', state: 'APPROVED', commit_id: head, body };
  writeFileSync(file('gh'), `#!/bin/sh
case "$1 $2" in
  'pr view') echo '{}' ;;
  'pr diff') echo style.css ;;
  'api graphql') echo '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[]}}}}}' ;;
  'api repos/${repo}/pulls/1') cat "$HOME/pr" ;;
  'api repos/${repo}/pulls?'*) cat "$HOME/pulls" ;;
  'api repos/${repo}/pulls/1/reviews'*) cat "$HOME/reviews" ;;
  'api repos/${repo}/pulls/1/comments'*) echo '[[]]' ;;
  'api repos/${repo}/contents/'*) echo '${Buffer.from(readFileSync(file('.headgate.yml'))).toString('base64')}' ;;
  'api repos/${repo}/statuses/'*) echo "$*" >> "$HOME/status" ;;
  *) exit 3 ;;
esac\n`, { mode: 0o700 });
  const entry = new URL('./headgate.mjs', import.meta.url).href;
  const adapter = new URL('../../scripts/headgate-cli-review.js', import.meta.url).href;
  function run({ pulls = [pr], reviews = [approval], scenario = '' } = {}) {
    mkdirSync(env.RUNNER_TEMP, { recursive: true });
    for (const [name, value] of Object.entries({ pr, pulls: [pulls], reviews: [reviews] })) writeFileSync(file(name), JSON.stringify(value));
    writeFileSync(file('status'), '');
    const script = `import fs from 'node:fs'; import cli from '${adapter}';
      cli.run = async ({ submitReview }) => {
        if (process.env.SCENARIO === 'moved') {
          const p = JSON.parse(fs.readFileSync('pr')); p.head.sha = 'b'.repeat(40);
          fs.writeFileSync('pr', JSON.stringify(p)); submitReview('', 1, {});
        }
        if (process.env.SCENARIO === 'cancel') process.kill(process.pid, 'SIGKILL');
        return { degraded: true };
      };
      await import('${entry}');`;
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
      cwd: root, encoding: 'utf8', env: { ...env, SCENARIO: scenario, REVIEW_MODE: scenario ? 'gate' : 'gate-replay' }, timeout: 10000,
    });
    if (!scenario) assert.equal(result.status, 0, result.stderr);
    return { ...result, published: readFileSync(file('status'), 'utf8') };
  }
  return { pr, approval, run, root, file, revision, git, env };
}

function runtime(t) {
  if (!process.env.HEADGATE_RUNTIME && process.env.HEADGATE_REQUIRE_GATE_BINARY !== '1') {
    t.skip('Set HEADGATE_RUNTIME for the pinned orchestrator contract');
    return false;
  }
  return true;
}

test('advanced main, duplicate SHA in either order, reviewer dismissal and label escalation', t => {
  if (!runtime(t)) return;
  const { pr, approval, run, env } = fixture(t);
  assert.match(run().published, /state=success/);
  const other = { ...pr, number: 2 };
  for (const pulls of [[pr, other], [other, pr]]) {
    const status = run({ pulls }).published;
    assert.match(status, /state=failure.*exactly one open PR/);
    assert.doesNotMatch(status, /state=success/);
  }
  const dismissed = { ...approval, state: 'DISMISSED' };
  const old = { target_url: `https://example.test/?headgate=${snapshot(pr, [pr], [approval]).stamp}` };
  assert.deepEqual(replayTargets([pr], () => [approval], () => old), []);
  assert.deepEqual(replayTargets([pr], () => [dismissed], () => old), ['1']);
  assert.match(run({ reviews: [dismissed] }).published, /state=pending.*dismissed/);
  pr.labels = [{ name: 'risk:R3' }, { name: 'risk-override:R3' }];
  assert.match(run().published, /state=pending.*audit mode/);
  assert.deepEqual(readdirSync(env.RUNNER_TEMP).filter(name => name.startsWith('review-head-')), []);
});

test('an interrupted review cannot poison the checkout, submit on a moved head or approve a provider failure', t => {
  if (!runtime(t)) return;
  const { run, file, git } = fixture(t);
  const stopped = run({ reviews: [], scenario: 'cancel' });
  assert.equal(stopped.signal, 'SIGKILL', stopped.stderr);
  rmSync(file('temp'), { recursive: true });
  assert.match(run().published, /state=success/);
  assert.equal(existsSync(file('.git/worktrees')), false);
  const moved = run({ reviews: [], scenario: 'moved' });
  assert.notEqual(moved.status, 0);
  assert.match(moved.stderr, /PR changed before review submission/);
  assert.doesNotMatch(moved.published, /state=success/);
  const failed = run({ reviews: [], scenario: 'inconclusive' });
  assert.notEqual(failed.status, 0);
  assert.match(failed.published, /state=pending.*INCONCLUSIVE/);
  assert.equal(git('branch', '--show-current'), 'main');
});

test('a binary browser script cannot hide behind a text patch', t => {
  const { pr, file, revision, run } = fixture(t);
  writeFileSync(file('danger.js'), '/*\0*/alert(1);');
  pr.head.sha = revision(['danger.js'], pr.head.sha);
  pr.labels = [{ name: 'risk:R3' }];
  assert.match(run().published, /state=failure.*binary content/);
});
