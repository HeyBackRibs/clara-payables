import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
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
