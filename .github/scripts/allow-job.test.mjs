import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const hook = fileURLToPath(new URL('../../scripts/mac-runner/allow-job.sh', import.meta.url));
const repo = 'HeyBackRibs/clara-payables';
const main = 'refs/heads/main';
const workflows = `${repo}/.github/workflows`;
const trusted = {
  GITHUB_REPOSITORY: repo,
  GITHUB_WORKFLOW_REF: `${workflows}/headgate.yml@${main}`,
  GITHUB_REF: main,
  GITHUB_EVENT_NAME: 'workflow_dispatch',
};

function check(env, expected) {
  const result = spawnSync('/bin/bash', [hook], { env, encoding: 'utf8' });
  assert.equal(result.status, expected, result.stderr);
}

for (const event of ['pull_request_target', 'schedule', 'issue_comment', 'workflow_dispatch']) {
  test(`allows HeadGate on main for ${event}`, () => {
    check({ ...trusted, GITHUB_EVENT_NAME: event }, 0);
  });
}

for (const key of Object.keys(trusted)) {
  test(`denies missing ${key}`, () => {
    const env = { ...trusted };
    delete env[key];
    check(env, 1);
  });
}

const merge = 'refs/pull/6/merge';
for (const [name, changes] of Object.entries({
  'PR-edited checks targeting the Mac': {
    GITHUB_EVENT_NAME: 'pull_request', GITHUB_REF: merge,
    GITHUB_WORKFLOW_REF: `${workflows}/headgate-checks.yml@${merge}`,
  },
  'checks copying the HeadGate name': { GITHUB_WORKFLOW_REF: `${workflows}/headgate-checks.yml@${main}` },
  'PR revision of HeadGate': { GITHUB_WORKFLOW_REF: `${workflows}/headgate.yml@${merge}` },
  'merge ref': { GITHUB_REF: merge },
  'non-main dispatch': { GITHUB_REF: 'refs/heads/topic' },
  'different repository': { GITHUB_REPOSITORY: 'fork/clara-payables' },
  'untrusted event': { GITHUB_EVENT_NAME: 'pull_request' },
})) {
  test(`denies ${name}`, () => {
    check({ ...trusted, GITHUB_WORKFLOW: 'HeadGate', GITHUB_JOB: 'review', ...changes }, 1);
  });
}

test('only a denied job on the installed Mac worker loses its unconditional step', {
  skip: process.platform !== 'darwin',
}, t => {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'allow-job-')));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const installed = join(root, 'allow-job.sh');
  copyFileSync(hook, installed);

  function worker(dir) {
    const bin = join(dir, 'runner/bin');
    mkdirSync(bin, { recursive: true });
    const path = join(bin, 'Runner.Worker');
    // macOS can kill a relocated system shell before it runs the fixture.
    copyFileSync('/opt/homebrew/bin/bash', path);
    return path;
  }

  function run(path, env, name) {
    const marker = join(root, name);
    const result = spawnSync(path, [
      '--noprofile', '--norc', '-c', ': > "$2.started"; /bin/bash "$1"; status=$?; : > "$2"; exit "$status"',
      path, installed, marker,
    ], { env: { ...env, HOME: root }, cwd: root });
    assert.ifError(result.error);
    assert.ok(existsSync(`${marker}.started`), 'worker must start before testing the hook');
    return { signal: result.signal, status: result.status, ran: existsSync(marker) };
  }

  const local = worker(root);
  const denied = { ...trusted, GITHUB_REF: merge };
  assert.deepEqual(run(local, denied, 'blocked'), { signal: 'SIGKILL', status: null, ran: false });
  assert.deepEqual(run(local, trusted, 'allowed'), { signal: null, status: 0, ran: true });
  const other = worker(join(root, 'other'));
  assert.deepEqual(run(other, denied, 'unrelated'), { signal: null, status: 1, ran: true });
});
