import assert from 'node:assert/strict';
import test from 'node:test';
import { contributors, decideGate } from './human-gate.mjs';

const head = 'abc';
const at = second => `2026-01-01T00:00:0${second}Z`;
const gate = {
  user: { login: 'headgate-code-reviewer[bot]', type: 'Bot' },
  state: 'APPROVED', commit_id: head, submitted_at: at(2),
};
const approval = {
  user: { login: 'Reviewer', type: 'User' }, author_association: 'MEMBER',
  state: 'APPROVED', commit_id: head, submitted_at: at(3),
};
const request = { ...approval, state: 'CHANGES_REQUESTED', submitted_at: at(4) };
const comment = { ...approval, state: 'COMMENTED', submitted_at: at(5) };
const clean = { state: 'success', reason: 'headgate_approved_no_blockers', description: 'HeadGate approved' };
const lowerRisk = { risk: 'R2', bot: clean, contributors: undefined };
const first = { sha: 'first', author: { login: 'Writer' }, committer: { login: 'Integrator' } };
const last = { sha: head, author: { login: 'Editor' }, committer: { login: 'Web-Flow' } };
const commits = [first, last];
const creation = { activity_type: 'branch_creation', before: '0'.repeat(40), after: 'base', actor: { login: 'Creator' } };
const push = { activity_type: 'push', before: 'base', after: 'old', actor: { login: 'Pusher' } };
const force = { activity_type: 'force_push', before: 'old', after: head, actor: { login: 'Rebaser' } };
const activity = [force, push, creation];
function decide(reviews, overrides) {
  return decideGate({
    risk: 'R3', head, author: 'Author', reviews, canApprove: () => true,
    contributors: contributors(commits, activity, head),
    bot: { state: 'failure', reason: 'r3_requires_human_review' }, ...overrides,
  });
}

test('R3 excludes authors, committers and branch pushers from approval but preserves their vetoes', () => {
  const identities = contributors(commits, [...activity, { activity_type: 'branch_deletion' }], head);
  assert.deepEqual(identities, new Set(['writer', 'integrator', 'editor', 'web-flow', 'creator', 'pusher', 'rebaser']));
  for (const login of identities) {
    const user = { type: 'User', login: login.toUpperCase() };
    assert.equal(decide([gate, { ...approval, user }]).state, 'failure', login);
    assert.equal(decide([gate, approval, { ...request, user }]).state, 'failure', login);
  }
  assert.equal(decide([gate, approval]).state, 'success');
});

test('R3 fails closed when commit identities or branch history are incomplete', () => {
  for (const rows of [[], [first], [{ ...first, author: null }, last], [first, { ...last, committer: {} }]]) {
    assert.equal(contributors(rows, activity, head), null);
  }
  for (const rows of [
    [], [push, creation], [force, creation], [force, push],
    [force, { ...push, actor: null }, creation], [force, push, { ...creation, actor: {} }],
    [force, { ...push, activity_type: 'branch_deletion' }, creation],
    [force, push, { ...creation, before: 'old' }],
  ]) assert.equal(contributors(commits, rows, head), null);
  for (const missing of [null, undefined]) {
    assert.equal(decide([gate, approval], { contributors: missing }).state, 'failure');
  }
});

test('only a reconciled same-head R3 rereview and later independent approval clear an App veto', () => {
  const blocked = { ...gate, id: 1, state: 'CHANGES_REQUESTED', submitted_at: at(1) };
  const rereview = { ...gate, id: 2, state: 'COMMENTED' };
  const reviews = [blocked, rereview, approval];
  const proof = { reconciledReviewId: rereview.id };
  assert.equal(decide(reviews, proof).state, 'success');
  assert.equal(decide(reviews, { reconciledReviewId: blocked.id }).state, 'failure');
  const dismissed = { ...gate, state: 'DISMISSED' };
  assert.equal(decide([blocked, dismissed, rereview, approval]).state, 'failure');
  assert.equal(decide(reviews, { ...proof, ...lowerRisk }).state, 'failure');
  assert.equal(decide(reviews, { ...proof, bot: { state: 'failure', reason: 'headgate_active_blockers' } }).state, 'failure');
  assert.equal(decide([blocked, rereview], proof).state, 'failure');
  assert.equal(decide([blocked, rereview, { ...approval, submitted_at: at(2) }], proof).state, 'failure');
  const veto = { ...request, user: { type: 'User', login: 'Other' } };
  assert.equal(decide([...reviews, veto], proof).state, 'failure');
  assert.equal(decide([blocked, rereview, { ...rereview, id: 3 }, approval], proof).state, 'failure');
});

test('dismissing the App approval revokes a previously passing lower-risk gate', () => {
  assert.equal(decide([gate], lowerRisk).state, 'success');
  assert.equal(decide([{ ...gate, state: 'DISMISSED' }], lowerRisk).state, 'failure');
});

test('only a clean R3 decision plus subsequent independent approval passes', () => {
  for (const options of [{}, { bot: clean }]) {
    assert.equal(decide([gate], options).state, 'failure');
    assert.equal(decide([gate, approval, comment], options).state, 'success');
  }
  assert.equal(decide([{ ...gate, state: 'COMMENTED' }, approval]).state, 'success');
  for (const reason of ['headgate_active_blockers', 'headgate_reconciliation_invalid', 'headgate_changes_requested']) {
    const bot = { state: 'failure', reason, description: 'Blocked' };
    assert.deepEqual(decide([gate, approval], { bot }), { state: 'failure', description: 'Blocked' });
  }
});

test('a decision cannot substitute for a trusted current HeadGate review', () => {
  assert.equal(decide([gate, approval], { bot: undefined }).state, 'failure');
  for (const reviews of [
    [], [{ ...gate, commit_id: 'old' }], [{ ...gate, user: { ...gate.user, type: 'User' } }],
    [{ ...gate, user: { login: 'other[bot]', type: 'Bot' } }],
    [gate, { ...gate, state: 'DISMISSED', submitted_at: at(3) }],
    [{ ...gate, state: 'CHANGES_REQUESTED' }, { ...gate, state: 'COMMENTED', submitted_at: at(3) }],
  ]) {
    assert.equal(decide([...reviews, { ...approval, submitted_at: at(4) }]).state, 'failure');
    assert.equal(decide(reviews, lowerRisk).state, 'failure');
  }
});

test('R3 rejects stale, premature, automated, author and unauthorized approvals', () => {
  for (const fields of [
    { commit_id: 'old' }, { submitted_at: at(1) }, { submitted_at: at(2) },
    { user: { type: 'Bot', login: 'Reviewer' } }, { user: { type: 'User', login: 'ci[bot]' } },
    { user: { type: 'User', login: 'author' } }, { performed_via_github_app: { id: 42 } },
    { author_association: 'CONTRIBUTOR' }, { state: 'DISMISSED' },
    { body: 'HeadGate approved this PR.' },
  ]) assert.equal(decide([gate, { ...approval, ...fields }]).state, 'failure', JSON.stringify(fields));
  assert.equal(decide([gate, approval], { canApprove: () => false }).state, 'failure');
  assert.equal(decide([gate, approval, { ...gate, state: 'COMMENTED', submitted_at: at(4) }]).state, 'failure');
  assert.equal(decide([gate, approval, { ...request, state: 'DISMISSED' }]).state, 'failure');
});

test('each authorized reviewer retains a veto until dismissal or a superseding approval', () => {
  const other = { ...approval, user: { type: 'User', login: 'Other' } };
  for (const options of [{}, lowerRisk]) {
    assert.equal(decide([gate, other, approval, request, comment], options).state, 'failure');
    assert.equal(decide([gate, other, { ...request, commit_id: 'old' }], options).state, 'failure');
    assert.equal(decide([gate, other, request, { ...comment, state: 'DISMISSED' }], options).state, 'success');
    assert.equal(decide([gate, request, { ...approval, submitted_at: at(5) }], options).state, 'success');
  }
  assert.deepEqual(decide([gate], lowerRisk), { state: 'success', description: clean.description });
  assert.equal(decide([gate, request], { ...lowerRisk, canApprove: () => false }).state, 'success');
});
