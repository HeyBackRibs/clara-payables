import assert from 'node:assert/strict';
import test from 'node:test';
import { commitIdentities, contributors, decideGate } from './human-gate.mjs';

const head = 'a'.repeat(40);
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
const first = { sha: 'first', author: { login: 'Writer' }, committer: { login: 'Integrator' },
  authors: [{ login: 'Writer' }, { login: 'Coauthor' }] };
const last = { sha: head, author: { login: 'Editor' }, committer: { login: 'Web-Flow' },
  authors: [{ login: 'Editor' }] };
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

const page = (nodes, totalCount = nodes.length, endCursor = null) => ({
  nodes, totalCount, pageInfo: { hasNextPage: !!endCursor, endCursor },
});
const actor = user => ({ user });
const node = ({ sha, author, committer, authors }) => ({ commit: {
  oid: sha, author: actor(author), committer: actor(committer), authors: page(authors.map(actor)),
} });
const response = commits => ({ data: { repository: { pullRequest: { commits } } } });

test('R3 paginates PR commits and individual author lists and excludes a non-pushing co-author', () => {
  const start = node(first);
  start.commit.authors = page([actor(first.author)], 2, 'authors-next');
  const identities = commitIdentities('owner/project', '6', (_, { owner, name, number, after, oid }) => {
    assert.equal(owner, 'owner');
    assert.equal(name, 'project');
    if (oid) {
      assert.equal(oid, first.sha);
      assert.equal(after, 'authors-next');
      return { data: { repository: { object: { oid, authors: page([actor(first.authors[1])], 2) } } } };
    }
    assert.equal(number, 6);
    if (!after) return response(page([start], 2, 'commits-next'));
    assert.equal(after, 'commits-next');
    return response(page([node(last)], 2));
  });
  assert.deepEqual(identities, commits);
  const writers = contributors(identities, activity, head);
  const coauthor = { ...approval, user: { type: 'User', login: 'COAUTHOR' } };
  assert.equal(decide([gate, coauthor], { contributors: writers }).state, 'failure');
  assert.equal(decide([gate, approval], { contributors: writers }).state, 'success');
});

test('R3 rejects incomplete connections, partial GraphQL errors and unmapped identities', () => {
  const row = node(first);
  const changed = fields => response(page([{ commit: { ...row.commit, ...fields } }]));
  for (const result of [
    null, { ...response(page([row])), errors: [{ message: 'partial' }] },
    response(page([row], 2)), response(page([row, row])), response(page([row], 2, 'repeated')),
    changed({ author: null }), changed({ committer: actor(null) }), changed({ authors: null }),
    changed({ authors: page([actor(first.author)], 2) }),
    changed({ authors: page([actor(first.author), actor(null)]) }),
    changed({ authors: page([actor(first.authors[1])]) }),
    changed({ authors: page([actor(first.author)], 2, 'missing') }),
  ]) assert.equal(commitIdentities('owner/project', '6', () => result), null);
});

test('R3 excludes authors, co-authors, committers and branch pushers from approval but preserves their vetoes', () => {
  const identities = contributors(commits, [...activity, { activity_type: 'branch_deletion' }], head);
  assert.deepEqual(identities, new Set(['writer', 'coauthor', 'integrator', 'editor', 'web-flow', 'creator', 'pusher', 'rebaser']));
  for (const login of identities) {
    const user = { type: 'User', login: login.toUpperCase() };
    assert.equal(decide([gate, { ...approval, user }]).state, 'failure', login);
    assert.equal(decide([gate, approval, { ...request, user }]).state, 'failure', login);
  }
  assert.equal(decide([gate, approval]).state, 'success');
});

test('a stacked merge keeps the chain intact and excludes its actor from approval', () => {
  const merge = { ...push, activity_type: 'pr_merge', actor: approval.user };
  const writers = contributors(commits, [force, merge, creation], head);
  assert.equal(decide([gate, approval], { contributors: writers }).state, 'failure');
  const other = { ...approval, user: { type: 'User', login: 'Other' } };
  assert.equal(decide([gate, other], { contributors: writers }).state, 'success');
  assert.equal(contributors(commits, [force, { ...merge, before: 'gap' }, creation], head), null);
});

test('R3 fails closed when commit identities or branch history are incomplete', () => {
  for (const rows of [
    [], [first], [{ ...first, author: null }, last], [first, { ...last, committer: {} }],
    ...[undefined, [], [first.author, null], [first.author, { login: ' ' }], [first.authors[1]]]
      .map(authors => [{ ...first, authors }, last]),
  ]) {
    assert.equal(contributors(rows, activity, head), null);
  }
  for (const rows of [
    [], [push, creation], [force, creation], [force, push],
    [force, { ...push, actor: null }, creation], [force, push, { ...creation, actor: {} }],
    [force, { ...push, activity_type: 'branch_deletion' }, creation],
    [force, { ...push, activity_type: 'unknown' }, creation],
    [force, push, { ...creation, before: 'old' }],
  ]) assert.equal(contributors(commits, rows, head), null);
  for (const missing of [null, undefined]) {
    assert.deepEqual(decide([gate, approval], { contributors: missing }),
      { state: 'failure', description: 'Cannot verify R3 contributor identities' });
  }
});

test('R3 asks non-owners for approval when there is no independent candidate to verify', () => {
  const review = { ...gate, state: 'COMMENTED' };
  const waiting = { state: 'failure', description: 'R3 requires independent approval after HeadGate on the current head' };
  for (const reviews of [
    [], [comment], [{ ...approval, commit_id: 'old' }], [{ ...approval, submitted_at: at(1) }],
    [{ ...approval, user: { type: 'User', login: 'author' } }],
    [{ ...approval, performed_via_github_app: { id: 42 } }], [{ ...approval, body: 'HeadGate approved this PR.' }],
    [approval, { ...request, state: 'DISMISSED' }],
  ]) assert.deepEqual(decide([review, ...reviews], { contributors: null }), waiting);
  assert.deepEqual(decide([review, request], { contributors: null }),
    { state: 'failure', description: 'Reviewer requested changes' });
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

const ownerReview = { ...gate, id: 2, state: 'COMMENTED' };
const ownerApproval = { id: 42, login: 'HeyBackRibs', head, created_at: at(3) };
const owner = { author: 'heybackribs', ownerApproval };

test('the owner author may sign a clean R3 hold without being independent of the commits', () => {
  for (const contributors of [null, new Set(['heybackribs'])]) {
    assert.deepEqual(decide([ownerReview], { ...owner, contributors, canApprove: login => login === ownerApproval.login }),
      { state: 'success', description: 'HeadGate and owner R3 sign-off passed' });
  }
  const awaiting = { author: owner.author };
  const pending = decide([ownerReview], awaiting);
  assert.equal(pending.state, 'failure');
  assert.ok(pending.description.endsWith(`/headgate approve ${head}`));
  assert.ok(pending.description.length <= 140);
  const untraced = { ...awaiting, contributors: null };
  assert.deepEqual(decide([ownerReview], untraced), pending);
  assert.deepEqual(decide([ownerReview, request], untraced), { state: 'failure', description: 'Reviewer requested changes' });
  assert.deepEqual(decide([ownerReview, approval], untraced),
    { state: 'failure', description: 'Cannot verify R3 contributor identities' });
  assert.doesNotMatch(decide([ownerReview]).description, /headgate approve/);
  assert.deepEqual(decide([ownerReview, approval], awaiting),
    { state: 'success', description: 'HeadGate and independent R3 review passed' });
});

test('owner sign-off requires a valid comment on this head after the latest review and live write permission', () => {
  for (const fields of [
    { id: undefined }, { id: 0 }, { id: '42' }, { login: 'Other' }, { head: 'b'.repeat(40) },
    { created_at: undefined }, { created_at: 'invalid' }, { created_at: at(1) }, { created_at: at(2) },
  ]) assert.equal(decide([ownerReview], { ...owner, ownerApproval: { ...ownerApproval, ...fields } }).state, 'failure');
  for (const options of [
    { author: 'Other' }, { author: 'Other', ownerApproval: { ...ownerApproval, login: 'Other' } },
    { canApprove: () => false }, { bot: clean }, { bot: { state: 'failure', reason: 'headgate_active_blockers' } },
  ]) assert.equal(decide([ownerReview], { ...owner, ...options }).state, 'failure');
  assert.equal(decide([gate], owner).state, 'failure');
  assert.equal(decide([ownerReview, { ...ownerReview, id: 3, submitted_at: at(4) }], owner).state, 'failure');
});

test('owner sign-off never clears human vetoes or unreconciled HeadGate requests', () => {
  const blocked = { ...gate, id: 1, state: 'CHANGES_REQUESTED', submitted_at: at(1) };
  const proof = { ...owner, reconciledReviewId: ownerReview.id, contributors: null };
  assert.equal(decide([blocked, ownerReview], owner).state, 'failure');
  assert.equal(decide([blocked, gate, ownerReview], owner).state, 'failure');
  assert.equal(decide([blocked, ownerReview], proof).state, 'success');
  for (const veto of [request, { ...request, commit_id: 'old', submitted_at: at(1) }]) {
    assert.deepEqual(decide([blocked, ownerReview, veto], proof),
      { state: 'failure', description: 'Reviewer requested changes' });
  }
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
