import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import test from 'node:test';
import { replayTargets, snapshot } from './replay-targets.mjs';
import { receipt, stampReview } from './review-evidence.mjs';

const repo = 'HeyBackRibs/clara-payables';
const app = { type: 'Bot', login: 'headgate-code-reviewer[bot]' };
const writer = { type: 'User', login: 'alice' };

// Only GitHub and the model boundary are simulated. Use a real clone and pinned gate.
function fixture(t, path = 'style.css', text = 'p { color: red; }') {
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
  for (const name of ['scripts/mac-runner', '.github/workflows']) mkdirSync(file(name), { recursive: true });
  writeFileSync(file('.headgate.yml'), 'auto-approval:\n  enabled: true\n  auto-merge:\n    enabled: false\n  human-review:\n    tiers: [R3]\n');
  writeFileSync(file('.github/version'), '1');
  writeFileSync(file('scripts/headgate-cli-review.js'), '');
  writeFileSync(file('scripts/mac-runner/setup-ai-clis.sh'), 'echo "$*" > "$HOME/check"\n');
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
  mkdirSync(dirname(file(path)), { recursive: true });
  writeFileSync(file(path), text);
  const head = revision([path], base);
  git('update-ref', 'refs/heads/topic', head);
  const pr = { number: 1, user: writer, state: 'open', draft: false, base: { sha: base, ref: 'main' },
    head: { sha: head, repo: { full_name: repo }, ref: 'topic' }, labels: [{ name: 'risk:R1' }] };
  const policy = git('rev-parse', 'HEAD:.headgate.yml', 'HEAD:.github', 'HEAD:scripts/headgate-cli-review.js',
    'HEAD:scripts/mac-runner').split('\n');
  const ledger = Buffer.from(JSON.stringify({ schema_version: 1, repository: repo, pr_number: 1, head_sha: head, findings: [] })).toString('base64');
  const block = JSON.stringify({ pr: 1, head_sha: head, reconciliation_failed: false, entries: [] });
  const reviewBody = (verdict, risk, complexity, route) => stampReview(
    `## Verdict: ${verdict}\n\n\`\`\`json-reconciliation\n${block}\n\`\`\`\n\n<!-- headgate-findings-ledger:base64:${ledger} -->`,
    receipt({ risk, complexity, route, policy }));
  const approval = { id: 123, user: app, submitted_at: '2026-12-10T10:00:00Z', state: 'APPROVED', commit_id: head,
    body: reviewBody('Ship It', 'R1', 'trivial', 'trivial') };
  writeFileSync(file('gh'), `#!/bin/sh
case "$1 $2" in
  'pr view') echo '{}' ;;
  'pr diff') echo '${path}' ;;
  'api graphql')
    if [ "$3" = '--input' ]; then
      if grep -q 'lastEditedAt'; then cat "$HOME/comment-node"; else cat "$HOME/identities"; fi
    else echo '{"data":{"repository":{"pullRequest":{"reviewThreads":{"nodes":[]}}}}}'; fi ;;
  'api repos/${repo}/activity?'*) cat "$HOME/activity" ;;
  'api repos/${repo}/collaborators/'*) cat "$HOME/permission" ;;
  'api repos/${repo}/pulls/1') cat "$HOME/pr" ;;
  'api repos/${repo}/pulls?'*) cat "$HOME/pulls" ;;
  'api repos/${repo}/pulls/1/files') echo '[[{"filename":"${path}"}]]' ;;
  'api repos/${repo}/pulls/1/reviews'*)
    if [ "$3 $4" = '--method POST' ]; then cat > "$HOME/posted"; exit; fi
    cat "$HOME/reviews"
    if [ -f "$HOME/late" ]; then mv "$HOME/late" "$HOME/reviews"; fi ;;
  'api repos/${repo}/issues/1/comments'*)
    cat "$HOME/comments"
    if [ -f "$HOME/edited" ]; then mv "$HOME/edited" "$HOME/comments"; fi ;;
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
      const run = cli.run;
      cli.run = async options => {
        const { submitReview } = options;
        if (['review', 'audit', 'block', 'claude-block'].includes(process.env.SCENARIO)) {
          return run({ ...options, spawn(cmd, args, { timeout, input }) {
            fs.appendFileSync('calls', cmd + ':' + timeout + '\\n');
            fs.writeFileSync(cmd === 'codex' ? 'codex.prompt' : 'claude.prompt', input);
            const result = process.env.SCENARIO === (cmd === 'codex' ? 'block' : 'claude-block')
              ? '## Verdict: REQUEST_CHANGES\\n\\n## Finding FAST-001\\n- Path: ${path}\\n- Line: 2\\n- Severity: high\\n- Category: correctness\\n- Evidence: No unit check\\n- Consequence: Incorrect payment\\n- Fix: Validate the unit'
              : '## Verdict: APPROVE\\n\\n## Findings\\n\\nNo findings.';
            return { status: 0, stdout: cmd === 'codex' ? result : JSON.stringify({
              type: 'result', subtype: 'success', is_error: false, result, modelUsage: { [args[2]]: {} },
            }) };
          } });
        }
        if (['moved', 'override'].includes(process.env.SCENARIO)) {
          const p = JSON.parse(fs.readFileSync('pr'));
          if (process.env.SCENARIO === 'moved') p.head.sha = 'b'.repeat(40);
          else p.labels.push({ name: 'risk-override:R3' });
          fs.writeFileSync('pr', JSON.stringify(p)); submitReview('', 1, {});
        }
        if (process.env.SCENARIO === 'cancel') process.kill(process.pid, 'SIGKILL');
        return { degraded: true, providers: ['codex'], models: 'codex:gpt-6.3-astra(xhigh)' };
      };
      await import('${entry}');`;
    const result = spawnSync(process.execPath, ['--input-type=module', '-e', script], {
      cwd: root, encoding: 'utf8', env: { ...env, SCENARIO: scenario,
        REVIEW_MODE: scenario === 'audit' ? 'audit' : scenario ? 'gate' : 'gate-replay' }, timeout: 10000,
    });
    if (!scenario) assert.equal(result.status, 0, result.stderr);
    return { ...result, published: readFileSync(file('status'), 'utf8') };
  }
  return { pr, approval, run, root, file, revision, git, env, policy, reviewBody };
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
  const { pr, approval, run, env, policy } = fixture(t);
  assert.match(run().published, /state=success/);
  const other = { ...pr, number: 2 };
  for (const pulls of [[pr, other], [other, pr]]) {
    const status = run({ pulls }).published;
    assert.match(status, /state=failure.*exactly one open PR/);
    assert.doesNotMatch(status, /state=success/);
  }
  const dismissed = { ...approval, state: 'DISMISSED' };
  const old = { target_url: `https://example.test/?headgate=${snapshot(pr, [pr], [approval], { policy }).stamp}` };
  assert.deepEqual(replayTargets([pr], () => [approval], () => old, { policy }), []);
  assert.deepEqual(replayTargets([pr], () => [dismissed], () => old, { policy }), ['1']);
  assert.match(run({ reviews: [dismissed] }).published, /state=pending.*dismissed/);
  pr.labels = [{ name: 'risk:R3' }, { name: 'risk-override:R3' }];
  assert.match(run().published, /state=pending.*audit mode/);
  assert.deepEqual(readdirSync(env.RUNNER_TEMP).filter(name => name.startsWith('review-head-')), []);
});

const applicationCI = `name: Application CI
on: [pull_request]
permissions:
  contents: read
jobs:
  checks:
    runs-on: ubuntu-24.04
    steps:
      - run: pytest
`;
for (const [path, text, scenario] of [
  ['payment.py', 'amount = 1', 'review'],
  ['.github/workflows/application-ci.yml', applicationCI, 'review'],
  ['.github/workflows/application-ci.yml', applicationCI, 'audit'],
]) test(`trivial R3 ${path} ${scenario} uses both reviewers and still needs human approval`, t => {
  if (!runtime(t)) return;
  const { pr, run, file, approval } = fixture(t, path, text);
  pr.labels = [{ name: 'risk:R3' }];
  const result = run({ reviews: [], scenario });
  assert.equal(result.status, 0, result.stderr + result.stdout);
  assert.match(result.published, /complexity=trivial route=complex/);
  assert.ok(result.stdout.includes(`  R3 ${path === 'payment.py' ? 'unlisted' : 'governance'}: ${path}\n`), result.stdout);
  assert.equal(readFileSync(file('check'), 'utf8').trim(), '--check complex');
  const calls = readFileSync(file('calls'), 'utf8').trim().split('\n').sort();
  assert.deepEqual(calls, ['/bin/bash:1200000', 'codex:1200000']);
  const { event, body } = JSON.parse(readFileSync(file('posted'), 'utf8'));
  assert.equal(event, 'COMMENT');
  const { clara_review: proof } = JSON.parse(body.match(/^```json-reconciliation\n(.+)$/m)[1]);
  assert.equal(proof.complexity, 'trivial');
  assert.equal(proof.route, 'complex');
  const comment = { ...approval, state: 'COMMENTED', body };
  assert.match(run({ reviews: [comment] }).published, /state=failure.*requires independent approval/);
  if (path !== 'payment.py' && scenario === 'review') {
    const race = run({ reviews: [], scenario: 'override' });
    assert.match(race.stderr, /PR changed before review submission/);
    assert.doesNotMatch(race.published, /state=success/);
  }
});

for (const [risk, path, scenario, reviewers, full] of [
  ['R3', 'payment.py', 'block', ['codex'], true],
  ['R3', 'payment.py', 'claude-block', ['codex', 'claude'], false],
  ['R2', 'tests/test_funnel.py', 'claude-block', ['claude'], true],
]) test(`${risk} after ${reviewers.join('+')} review sends ${full ? 'the full diff' : 'only the delta'} to the next reviewers`, t => {
  if (!runtime(t)) return;
  const { pr, approval, run, file, revision, git } = fixture(t, path, 'original = 1\namount = 1\n');
  pr.labels = [{ name: `risk:${risk}` }];
  const first = run({ reviews: [], scenario });
  assert.equal(first.status, 0, first.stderr + first.stdout);
  const calls = () => readFileSync(file('calls'), 'utf8').trim().split('\n');
  const firstCalls = risk === 'R2' ? ['/bin/bash:600000'] : ['codex:1200000', '/bin/bash:1200000'].slice(0, reviewers.length);
  assert.deepEqual(calls(), firstCalls);
  if (scenario === 'block') assert.match(readFileSync(file('summary'), 'utf8'), /Reviewer attempts for #1 .*: 1 .*codex:/);
  const { event, body } = JSON.parse(readFileSync(file('posted'), 'utf8'));
  assert.equal(event, 'REQUEST_CHANGES');
  const { clara_review: proof } = JSON.parse(body.match(/^```json-reconciliation\n(.+)$/m)[1]);
  assert.deepEqual(proof.reviewers.map(r => r.provider), reviewers);
  if (risk === 'R2') assert.equal(proof.route, 'fast-standard');
  const reviews = [{ ...approval, state: 'CHANGES_REQUESTED', body }];
  assert.match(run({ reviews }).published, /state=failure/);
  writeFileSync(file('comments'), '[[]]');
  writeFileSync(file(path), 'original = 1\namount = 2\n');
  pr.head.sha = revision([path], pr.head.sha);
  git('update-ref', 'refs/heads/topic', pr.head.sha);
  const next = run({ reviews, scenario: 'review' });
  assert.equal(next.status, 0, next.stderr + next.stdout);
  const nextCalls = risk === 'R2' ? ['codex:600000'] : ['codex:1200000', '/bin/bash:1200000'];
  assert.deepEqual(calls(), [...firstCalls, ...nextCalls]);
  if (risk === 'R3') assert.match(readFileSync(file('summary'), 'utf8'), /Reviewer attempts for #1 .*: 2 .*codex:.*claude:/);
  for (const reviewer of risk === 'R2' ? ['codex'] : ['codex', 'claude']) {
    const prompt = readFileSync(file(`${reviewer}.prompt`), 'utf8');
    if (full) {
      assert.match(prompt, /Inspect the whole change/);
      assert.match(prompt, /\+original = 1\n\+amount = 2/);
    } else {
      assert.match(prompt, /Diff since previous review/);
      assert.match(prompt, /-amount = 1\n\+amount = 2/);
      assert.doesNotMatch(prompt, /\+original = 1/);
      assert.doesNotMatch(next.stdout, /Restored full review scope/);
    }
  }
});

for (const path of ['tests/test_funnel.py', 'payables/templates/pilot.html']) {
  test(`small R2 review of ${path} needs only Sonnet`, t => {
    if (!runtime(t)) return;
    const { pr, run, file } = fixture(t, path);
    pr.labels = [{ name: 'risk:R2' }];
    const result = run({ reviews: [], scenario: 'review' });
    assert.equal(result.status, 0, result.stderr + result.stdout);
    assert.match(result.published, /complexity=trivial route=fast-standard/);
    assert.equal(readFileSync(file('calls'), 'utf8'), '/bin/bash:600000\n');
    assert.equal(JSON.parse(readFileSync(file('posted'), 'utf8')).event, 'APPROVE');
  });
}

test('hosted CI replay requires both models and rechecks approval, access, policy and model changes', t => {
  if (!runtime(t)) return;
  const { pr, approval, run, file, policy, reviewBody } = fixture(t, '.github/workflows/application-ci.yml',
    applicationCI.replace('run: pytest', 'run: |\n          exit 0'));
  const head = pr.head.sha;
  pr.labels = [{ name: 'risk:R3' }];
  pr.commits = 1;
  const comment = { ...approval, state: 'COMMENTED', body: reviewBody('Human Review Required', 'R3', 'trivial', 'complex') };
  const independent = { ...approval, id: 124, user: { type: 'User', login: 'carol' }, author_association: 'COLLABORATOR',
    submitted_at: '2026-12-10T10:01:00Z', body: 'Checked the rollout.' };
  const reviews = [comment, independent];
  const save = (name, data) => writeFileSync(file(name), JSON.stringify(data));
  const page = nodes => ({ nodes, totalCount: nodes.length, pageInfo: { hasNextPage: false } });
  const author = { user: writer };
  const commit = { oid: head, author, committer: author, authors: page([author, { user: { login: 'bob' } }]) };
  save('identities', { data: { repository: { pullRequest: { commits: page([{ commit }]) } } } });
  save('activity', [[{ activity_type: 'branch_creation', before: '0'.repeat(40), after: head, actor: writer }]]);
  save('permission', { permission: 'write' });
  // Reproduce the old R3 Codex-only receipt without minting one under the new policy.
  const single = reviewBody('Human Review Required', 'R2', 'trivial', 'standard').replace('"risk":"R2"', '"risk":"R3"');
  assert.match(run({ reviews: [{ ...comment, body: single }, independent] }).published, /state=pending.*audit mode/);
  assert.match(run({ reviews: [comment] }).published, /state=failure.*requires independent approval/);
  pr.commits = 2;
  assert.match(run({ reviews }).published, /state=failure.*Cannot verify R3 contributor identities/);
  pr.commits = 1;
  save('late', [reviews]);
  const racing = run({ reviews: [comment] }).published;
  assert.match(racing, /state=pending.*inputs changed/);
  assert.doesNotMatch(racing, /[?]headgate=/);
  const targets = (published, options = {}) => replayTargets([pr], () => reviews,
    () => ({ target_url: published.match(/target_url=(\S+)/)[1] }), { policy, canApprove: () => true, env: {}, ...options });
  assert.deepEqual(targets(racing), ['1']);
  const passed = run({ reviews }).published;
  assert.match(passed, /state=success.*independent R3 review passed/);
  assert.deepEqual(targets(passed), []);
  assert.deepEqual(targets(passed, { policy: [...policy.slice(0, 3), 'd'.repeat(40)] }), ['1']);
  assert.deepEqual(targets(passed, { env: { HEADGATE_COMPLEX_CLAUDE_MODEL: 'different-model' } }), ['1']);
  assert.deepEqual(targets(passed, { canApprove: () => false }), ['1']);
  assert.deepEqual(targets(passed, { canApprove: () => { throw Error('permission unavailable'); } }), ['1']);
  save('permission', { permission: 'read' });
  assert.match(run({ reviews }).published, /state=failure.*independent approval/);
  save('permission', { permission: 'write' });
  assert.match(run({ reviews: [comment, { ...independent, user: { type: 'User', login: 'bob' } }] }).published,
    /state=failure.*independent approval/);
});

test('sole owner signs off through a live PR comment only after the current complex R3 review', t => {
  if (!runtime(t)) return;
  const { pr, approval, run, file, reviewBody, env } = fixture(t);
  const owner = { type: 'User', id: 42, login: 'HeyBackRibs' };
  pr.base.repo = { full_name: repo, private: true, owner };
  pr.user = owner;
  pr.labels = [{ name: 'risk:R3' }, { name: 'risk-override:R3' }];
  env.GITHUB_EVENT_NAME = 'issue_comment';
  env.GITHUB_ACTOR = owner.login;
  const model = { ...approval, state: 'COMMENTED', body: reviewBody('Human Review Required', 'R3', 'trivial', 'complex') };
  const signed = { id: 321, node_id: 'IC_321', user: owner, author_association: 'OWNER', performed_via_github_app: null,
    body: `/headgate approve ${pr.head.sha}`, created_at: '2026-12-10T10:01:00Z', updated_at: '2026-12-10T10:01:00Z' };
  const save = (comments, name = 'comments') => writeFileSync(file(name), JSON.stringify([comments]));
  writeFileSync(file('permission'), '{"permission":"admin"}');
  save([]);
  assert.match(run({ reviews: [model] }).published, /state=failure.*[/]headgate approve /);
  save([signed]);
  assert.match(run({ reviews: [] }).published, /state=pending.*No review/);
  assert.match(run({ reviews: [approval] }).published, /state=pending.*audit mode/);
  const editHistory = lastEditedAt => writeFileSync(file('comment-node'),
    JSON.stringify({ data: { node: { id: signed.node_id, lastEditedAt } } }));
  editHistory(signed.created_at);
  assert.match(run({ reviews: [model] }).published, /state=failure.*[/]headgate approve /);
  editHistory(null);
  assert.match(run({ reviews: [model] }).published, /state=success.*owner R3 sign-off passed/);
  const newer = { ...model, id: 125, submitted_at: '2026-12-10T10:02:00Z' };
  assert.match(run({ reviews: [model, newer] }).published, /state=failure/);
  const veto = { ...newer, state: 'CHANGES_REQUESTED', body: model.body.replace('Human Review Required', 'Needs Work') };
  assert.match(run({ reviews: [model, veto] }).published, /state=failure.*requested changes/);
  save([], 'edited');
  const raced = run({ reviews: [model] }).published;
  assert.match(raced, /state=pending.*inputs changed/);
  assert.doesNotMatch(raced, /[?]headgate=/);
  assert.match(run({ reviews: [model] }).published, /state=failure/);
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
  assert.doesNotMatch(failed.published, /[?]headgate=/);
  assert.equal(git('branch', '--show-current'), 'main');
});

test('a binary browser script cannot hide behind a text patch', t => {
  const { pr, file, revision, run } = fixture(t);
  writeFileSync(file('danger.js'), '/*\0*/alert(1);');
  pr.head.sha = revision(['danger.js'], pr.head.sha);
  pr.labels = [{ name: 'risk:R3' }];
  assert.match(run().published, /state=failure.*binary content/);
});
