import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import test from 'node:test';
import { decideGate } from './human-gate.mjs';
import { gateEvidence, receipt, stampReview } from './review-evidence.mjs';

const context = { repo: 'org/repo', number: 6, head: 'a'.repeat(40), policy: 'b'.repeat(40), risk: 'R3', complexity: 'complex' };
const { head, repo, number, risk } = context;
const proof = receipt(context);
const blocker = { id: 'CODEX-001', severity: 'high' };
const closed = {
  prior_finding_ref: blocker.id, status: 'RETRACTED', maintainer_comment_id: 42,
  thread_id: null, automation_eligible: false, blocks_automation: false,
};

function body(entries = [], findings = []) {
  const ledger = { schema_version: 1, repository: repo, pr_number: number, head_sha: head, findings };
  const reconciliation = { pr: number, head_sha: head, reconciliation_failed: false, entries };
  return `\`\`\`json-reconciliation\n${JSON.stringify(reconciliation)}\n\`\`\`\n\n<!-- headgate-findings-ledger:base64:${Buffer.from(JSON.stringify(ledger)).toString('base64')} -->`;
}

const request = {
  id: 1, user: { login: 'headgate-code-reviewer[bot]', type: 'Bot' }, commit_id: head,
  submitted_at: '2026-01-01T00:00:01Z', state: 'CHANGES_REQUESTED', body: stampReview(body([], [blocker]), proof),
};
const comment = {
  ...request, id: 2, submitted_at: '2026-01-01T00:00:02Z', state: 'COMMENTED', body: stampReview(body([closed]), proof),
};
const approval = {
  id: 3, user: { login: 'Reviewer', type: 'User' }, author_association: 'MEMBER', commit_id: head,
  submitted_at: '2026-01-01T00:00:03Z', state: 'APPROVED',
};

test('an unchanged R1 head needs a new audit after escalation even with independent approval', () => {
  const low = { ...context, risk: 'R1', complexity: 'trivial' };
  const app = { ...request, state: 'APPROVED', body: stampReview(body(), receipt(low)) };
  assert.deepEqual(gateEvidence([app], low).rows, [app]);
  assert.ok(gateEvidence([app, approval], context).pending);
  assert.ok(gateEvidence([{ ...app, state: 'DISMISSED' }], low).pending);
});

test('missing, weaker, stale-policy or incomplete reviewer evidence cannot authorize replay', () => {
  for (const candidate of [
    body(),
    stampReview(body(), { ...proof, risk: 'R2' }),
    stampReview(body(), receipt({ ...context, complexity: 'standard' })),
    stampReview(body(), { ...proof, policy: 'c'.repeat(40) }),
    stampReview(body(), { ...proof, reviewers: proof.reviewers.slice(1) }),
  ]) assert.ok(gateEvidence([{ ...comment, body: candidate }, approval], context).pending);
});

test('only a substantive rereview closing the same high blocker can supersede the App veto', () => {
  assert.ok(gateEvidence([request, { ...comment, body: 'Looks good' }, approval], context).pending);
  for (const entries of [[], [{ ...closed, prior_finding_ref: 'other' }], [{ ...closed, status: 'STILL OPEN' }]]) {
    const review = { ...comment, body: stampReview(body(entries), proof) };
    assert.deepEqual(gateEvidence([request, review, approval], context).rows, [request, review]);
  }
  assert.deepEqual(gateEvidence([request, comment, approval], context).rows, [comment]);
});

test('evaluate-gate and independent review release only a validated same-head R3 closure', t => {
  const { HEADGATECTL_BIN, HEADGATE_RUNTIME, HEADGATE_REQUIRE_GATE_BINARY, PATH } = process.env;
  const bin = [HEADGATECTL_BIN, HEADGATE_RUNTIME && `${HEADGATE_RUNTIME}/tools/headgatectl/target/release/headgatectl`]
    .find(path => path && existsSync(path)) || 'headgatectl';
  try {
    execFileSync(bin, ['--help'], { stdio: 'ignore' });
  } catch (error) {
    if (error.code !== 'ENOENT' || HEADGATE_REQUIRE_GATE_BINARY === '1') throw error;
    return t.skip('Set HEADGATECTL_BIN or HEADGATE_RUNTIME to run the gate contract');
  }

  function evaluate(entry, human) {
    const reviews = [request, { ...comment, body: stampReview(body([entry]), proof) }];
    if (human) reviews.push(human);
    const { rows, reconciledReviewId } = gateEvidence(reviews, context);
    assert.ok(rows);
    const output = execFileSync(bin, ['evaluate-gate'], { encoding: 'utf8', env: {
      PATH, GITHUB_REPOSITORY: repo, PR_NUMBER: String(number), HEAD_SHA: head, RISK_TIER: risk,
      HUMAN_REVIEW_TIERS: '["R3"]', HAS_PRIOR_FINDINGS: 'true', REVIEWS_JSON: JSON.stringify(rows),
    } });
    const bot = Object.fromEntries([...output.matchAll(/^(state|reason)=(.+)$/gm)].map(([, key, value]) => [key, value]));
    return decideGate({ risk, bot, reviews, head, reconciledReviewId, author: 'Writer',
      contributors: new Set(['writer']), canApprove: login => login === 'Reviewer' }).state;
  }

  assert.equal(evaluate(closed), 'failure');
  assert.equal(evaluate(closed, approval), 'success');
  assert.equal(evaluate(closed, { ...approval, state: 'DISMISSED' }), 'failure');
  assert.equal(evaluate({ ...closed, status: 'STILL OPEN', blocks_automation: true }, approval), 'failure');
  assert.equal(evaluate({ ...closed, automation_eligible: 'false' }, approval), 'failure');
});
