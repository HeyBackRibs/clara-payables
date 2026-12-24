import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import test from 'node:test';
import { decideGate } from './human-gate.mjs';
import { canReviewDelta, gateEvidence, receipt, stampReview } from './review-evidence.mjs';

const context = { repo: 'org/repo', number: 6, head: 'a'.repeat(40), policy: 'b'.repeat(40),
  risk: 'R3', complexity: 'complex', route: 'complex' };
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

test('a higher route alone does not give a new reviewer a baseline for a delta', () => {
  const required = { ...context, risk: 'R2', complexity: 'trivial', route: 'fast-standard' };
  const reviewed = route => [{ ...comment, body: stampReview(body(), receipt({ ...required, route })) }];
  assert.equal(canReviewDelta(reviewed('fast-standard'), required), true);
  assert.equal(canReviewDelta(reviewed('standard'), required), false);
  assert.equal(canReviewDelta(reviewed('complex'), required), false);
});

test('an unchanged R1 head needs a new audit after escalation even with independent approval', () => {
  const low = { ...context, risk: 'R1', complexity: 'trivial', route: 'trivial' };
  const app = { ...request, state: 'APPROVED', body: stampReview(body(), receipt(low)) };
  assert.deepEqual(gateEvidence([app], low).rows, [app]);
  assert.ok(gateEvidence([app, approval], context).pending);
  assert.ok(gateEvidence([{ ...app, state: 'DISMISSED' }], low).pending);
});

test('tiny R3 changes require both reviewers even if the requested route is weaker', () => {
  const sensitive = { ...context, complexity: 'trivial' };
  const dual = receipt(sensitive);
  assert.deepEqual(dual.reviewers.map(r => r.provider).sort(), ['claude', 'codex']);
  const review = candidate => ({ ...comment, body: stampReview(body(), candidate) });
  const audit = review(dual);
  assert.deepEqual(gateEvidence([audit], sensitive).rows, [audit]);
  for (const route of ['trivial', 'fast-standard', 'standard']) {
    const weak = { ...sensitive, route };
    assert.throws(() => receipt(weak), /route/);
    const single = { ...receipt({ ...weak, risk: 'R2' }), risk: 'R3' };
    assert.ok(gateEvidence([review(single), approval], weak).pending);
    assert.ok(gateEvidence([review(single), approval], sensitive).pending);
    assert.ok(gateEvidence([review({ ...single, route: 'complex' })], sensitive).pending);
    assert.ok(gateEvidence([review({ ...dual, route })], weak).pending);
    assert.deepEqual(gateEvidence([audit], weak).rows, [audit]);
  }
});

test('neither a missing nor a malformed route can default to measured complexity', () => {
  for (const route of [undefined, null, '', 'unknown', 'COMPLEX', ['complex']]) {
    const invalid = { ...context, route };
    assert.throws(() => receipt(invalid), /route/);
    assert.ok(gateEvidence([comment], invalid).pending);
    const review = { ...comment, body: stampReview(body(), { ...proof, route }) };
    assert.ok(gateEvidence([review], context).pending);
  }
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

test('an early veto has no authority to clear R3 or serve as a delta baseline', () => {
  const solo = receipt(context, true);
  assert.deepEqual(solo.reviewers, [proof.reviewers[0]]);
  const veto = { ...request, body: stampReview(body([], [blocker]), solo) };
  assert.deepEqual(gateEvidence([veto, approval], context), { rows: [veto] });
  assert.equal(canReviewDelta([veto], context), false);
  assert.equal(canReviewDelta([veto, comment], context), true);
  assert.equal(canReviewDelta([comment], { ...context, head: 'c'.repeat(40) }), false);
  for (const state of ['COMMENTED', 'APPROVED']) {
    assert.ok(gateEvidence([{ ...comment, state, body: stampReview(body(), solo) }, approval], context).pending);
  }
  const open = { ...comment, body: stampReview(body(), proof) };
  assert.deepEqual(gateEvidence([veto, open, approval], context), { rows: [veto, open] });
  assert.deepEqual(gateEvidence([veto, comment, approval], context), { rows: [comment], reconciledReviewId: comment.id });
});

test('a current R3 comment cannot authorize a blocking or unreadable findings ledger', () => {
  const verdict = rows => ({ ...comment, body: stampReview(body([], rows), proof) });
  for (const finding of [blocker, { ...blocker, severity: 'critical' }, { id: 'bad' }]) {
    assert.ok(gateEvidence([verdict([finding])], context).pending);
  }
  const invalid = { ...comment, body: stampReview(body().replace(/base64:[^ ]+/, 'base64:AAAA'), proof) };
  assert.ok(gateEvidence([invalid], context).pending);
  const advisory = verdict([{ ...blocker, severity: 'medium' }]);
  assert.deepEqual(gateEvidence([advisory], context).rows, [advisory]);
});

test('only a substantive rereview closing the same high blocker can supersede the App veto', () => {
  assert.ok(gateEvidence([request, { ...comment, body: 'Looks good' }, approval], context).pending);
  for (const entries of [[], [{ ...closed, prior_finding_ref: 'other' }], [{ ...closed, status: 'STILL OPEN' }]]) {
    const review = { ...comment, body: stampReview(body(entries), proof) };
    assert.deepEqual(gateEvidence([request, review, approval], context).rows, [request, review]);
  }
  assert.deepEqual(gateEvidence([request, comment, approval], context).rows, [comment]);
});

const critical = { id: 'CODEX-002', severity: 'critical', location: { path: 'src/pay.js', start_line: 12 } };
const resolved = {
  prior_finding_ref: critical.id, status: 'RESOLVED', thread_id: 'PRRT_002',
  automation_eligible: true, blocks_automation: false,
};
const prior = {
  prior_finding_ref: 'CODEX-003 (src/pay.js:41, r1)', status: 'STILL OPEN', thread_id: 'PRRT_003',
  automation_eligible: false, blocks_automation: true,
};
const second = { ...comment, state: 'CHANGES_REQUESTED', body: stampReview(body([], [critical]), proof) };
const rereview = entries => ({
  ...comment, id: 4, submitted_at: '2026-01-01T00:00:04Z', body: stampReview(body(entries), proof),
});

test('a clean comment must account for both same-head requests before independent approval can release R3', () => {
  const human = { ...approval, id: 5, submitted_at: '2026-01-01T00:00:05Z' };
  const partial = rereview([resolved]);
  assert.deepEqual(gateEvidence([second, request, partial, human], context), { rows: [request, second, partial] });
  const complete = rereview([resolved, closed]);
  assert.deepEqual(gateEvidence([request, second, complete, human], context),
    { rows: [complete], reconciledReviewId: complete.id });
});

test('verified intermediate dispositions survive later rounds but plain comments do not clear a veto', () => {
  const final = rereview([resolved]);
  const intermediate = { ...second, body: stampReview(body([closed], [critical]), proof) };
  const released = { rows: [final], reconciledReviewId: final.id };
  assert.deepEqual(gateEvidence([request, intermediate, final], context), released);
  const solo = receipt(context, true);
  const unconfirmed = { ...second, body: stampReview(body([{ ...resolved, prior_finding_ref: blocker.id }], [critical]), solo) };
  assert.deepEqual(gateEvidence([request, unconfirmed, final], context), { rows: [request, unconfirmed, final] });
  const later = { ...second, id: 3, submitted_at: approval.submitted_at };
  assert.deepEqual(gateEvidence([request, comment, later, final], context), released);
  for (const unverified of ['Looks good', body([closed]), stampReview(body([closed]), { ...proof, risk: 'R2' })]) {
    const rows = [request, { ...comment, body: unverified }, later, final];
    assert.deepEqual(gateEvidence(rows, context), { rows });
  }
});

test('a solo veto can carry maintainer dispositions only alongside a new Codex blocker', () => {
  const solo = receipt(context, true);
  const veto = (entry, finding = critical) => ({ ...second, body: stampReview(body([entry], [finding]), solo) });
  const final = rereview([{ ...closed, prior_finding_ref: critical.id, maintainer_comment_id: 43 }]);
  for (const status of ['RETRACTED', 'SUPERSEDED']) {
    const rows = [request, veto({ ...closed, status }), final];
    assert.deepEqual(gateEvidence(rows, context), { rows: [final], reconciledReviewId: final.id });
  }
  for (const invalid of [{ maintainer_comment_id: undefined }, { maintainer_comment_id: 0 }, { automation_eligible: true }]) {
    const rows = [request, veto({ ...closed, ...invalid }), final];
    assert.deepEqual(gateEvidence(rows, context), { rows });
  }
  const other = { ...critical, id: 'CLAUDE-002' };
  const wrongProvider = [request, veto(closed, other), rereview([{ ...resolved, prior_finding_ref: other.id }])];
  assert.deepEqual(gateEvidence(wrongProvider, context), { rows: wrongProvider });

  // The prior blocker justifies the veto but cannot qualify the new medium finding for early exit.
  const open = { ...prior, prior_finding_ref: blocker.id };
  const advisory = [request, veto(open, { ...critical, severity: 'medium' }), rereview([closed])];
  assert.deepEqual(gateEvidence(advisory, context), { rows: advisory });
});

test('blocking prior entries require explicit terminal coverage even without new ledger findings', () => {
  const earlier = { ...request, body: stampReview(body([prior]), proof) };
  const disposition = { ...prior, status: 'SUPERSEDED', blocks_automation: false };
  for (const entries of [[resolved], [resolved, { ...prior, blocks_automation: false }]]) {
    const rows = [earlier, second, rereview(entries)];
    assert.deepEqual(gateEvidence(rows, context), { rows });
  }
  const final = rereview([resolved, disposition]);
  assert.deepEqual(gateEvidence([earlier, second, final], context), { rows: [final], reconciledReviewId: final.id });
});

test('a reused finding ID cannot share a bare disposition or inherit an earlier closure', () => {
  const reused = { ...critical, id: blocker.id };
  for (const entries of [[], [closed]]) {
    const repeated = { ...second, body: stampReview(body(entries, [reused]), proof) };
    for (const final of [rereview([]), rereview([closed])]) {
      const rows = [request, repeated, final];
      assert.deepEqual(gateEvidence(rows, context), { rows });
    }
  }
});

test('malformed and conflicting earlier evidence cannot be discarded by a later clean review', () => {
  const final = rereview([resolved, closed]);
  for (const invalid of [
    body([], []), body([], [blocker, blocker]), body([], [blocker, { id: 'other' }]),
    body([{ ...resolved, blocks_automation: true }], [blocker]),
    body([{ ...resolved, automation_eligible: 'false' }], [blocker]),
    body([resolved, { ...resolved, status: 'STILL OPEN', automation_eligible: false }], [blocker]),
    body([], [blocker]).replace(/base64:[^ ]+/, 'base64:AAAA'),
  ]) {
    const rows = [{ ...request, body: stampReview(invalid, proof) }, final];
    assert.deepEqual(gateEvidence(rows, context), { rows });
  }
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
