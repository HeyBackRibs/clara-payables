import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join, resolve } from 'node:path';
import test from 'node:test';

test('finalize resolves the eligible bot thread as the App, not the read-only workflow', t => {
  const { HEADGATECTL_BIN, HEADGATE_RUNTIME, PATH } = process.env;
  const binary = [HEADGATECTL_BIN,
    HEADGATE_RUNTIME && join(HEADGATE_RUNTIME, 'tools/headgatectl/target/release/headgatectl'),
    ...(PATH || '').split(delimiter).filter(Boolean).map(dir => join(dir, 'headgatectl')),
  ].find(path => path && existsSync(path));
  if (!binary) {
    if (process.env.HEADGATE_REQUIRE_GATE_BINARY === '1') assert.fail('Required headgatectl binary not found');
    return t.skip('Set HEADGATECTL_BIN or HEADGATE_RUNTIME to run the reconciliation replay');
  }

  const cwd = mkdtempSync(join(tmpdir(), 'headgate-reconcile-'));
  t.after(() => rmSync(cwd, { recursive: true, force: true }));
  const bot = { login: 'headgate-code-reviewer[bot]', type: 'Bot' };
  const ledger = { schema_version: 1, repository: 'owner/repo', pr_number: 7, head_sha: 'a'.repeat(40), findings: [] };
  const entries = ['fixed', 'open', 'human'].map(id => ({
    thread_id: id, prior_finding_ref: `IC_${id}`, status: id === 'open' ? 'STILL OPEN' : 'RESOLVED',
    automation_eligible: id === 'fixed', blocks_automation: id === 'open',
  }));
  const recon = { pr: ledger.pr_number, head_sha: ledger.head_sha, reconciliation_failed: false, entries };
  const body = ['```json-findings-ledger', JSON.stringify(ledger), '```',
    '```json-reconciliation', JSON.stringify(recon), '```'].join('\n');
  const review = { id: 1, user: bot, commit_id: ledger.head_sha, state: 'COMMENTED', body };
  const nodes = entries.map(({ thread_id: id, prior_finding_ref }) => ({
    id, isResolved: false, comments: { nodes: [{ id: prior_finding_ref, author: id === 'human' ? { login: 'alice' } : bot }] },
  }));
  const threads = { data: { repository: { pullRequest: { reviewThreads: { nodes } } } } };

  symlinkSync(process.execPath, join(cwd, 'node'));
  writeFileSync(join(cwd, 'gh'), `#!/usr/bin/env node
const { appendFileSync } = require('node:fs');
const [command, endpoint, ...args] = process.argv.slice(2);
if (command !== 'api') process.exit(1);
if (endpoint === 'repos/owner/repo/pulls/7/reviews') {
  console.log(JSON.stringify(${JSON.stringify([[review]])}));
} else if (endpoint === 'graphql' && args.some(a => a.startsWith('query=query') && a.includes('reviewThreads'))) {
  console.log(JSON.stringify(${JSON.stringify(threads)}));
} else if (endpoint === 'graphql' && args.some(a => a.startsWith('query=mutation') && a.includes('resolveReviewThread'))) {
  const id = args.find(a => a.startsWith('threadId=')).slice('threadId='.length);
  appendFileSync('attempts', process.env.GH_TOKEN + ':' + id + '\\n');
  if (process.env.GH_TOKEN !== 'app-write') process.exit(1);
  appendFileSync('resolved', id + '\\n');
  console.log(JSON.stringify({ data: { resolveReviewThread: { thread: { id, isResolved: true } } } }));
} else process.exit(1);
`, { mode: 0o700 });

  const finalize = extra => execFileSync(resolve(binary), ['finalize'], { cwd, env: {
    PATH: cwd, HOME: cwd, GITHUB_REPOSITORY: ledger.repository, PR_NUMBER: String(ledger.pr_number),
    HEAD_SHA: ledger.head_sha, OPT_IN: 'false', SHOULD_REVIEW: 'true', RUN_RECONCILE: 'true',
    GH_TOKEN: 'workflow-read', ...extra,
  } });
  // finalize can succeed even when reconciliation only emits a warning. Check the writes themselves.
  finalize({});
  assert.equal(existsSync(join(cwd, 'resolved')), false);
  finalize({ APP_TOKEN: 'app-write' });
  assert.equal(readFileSync(join(cwd, 'attempts'), 'utf8'), 'workflow-read:fixed\napp-write:fixed\n');
  assert.equal(readFileSync(join(cwd, 'resolved'), 'utf8'), 'fixed\n');
});
