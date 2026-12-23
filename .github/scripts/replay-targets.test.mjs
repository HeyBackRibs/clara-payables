import assert from 'node:assert/strict';
import test from 'node:test';
import { replayTargets, snapshot } from './replay-targets.mjs';

const head = 'a'.repeat(40);
const owner = { login: 'HeyBackRibs', id: 42, type: 'User' };
const repo = { full_name: 'HeyBackRibs/clara-payables', private: true, owner };
const pr = { number: 7, head: { sha: head }, base: { repo }, user: owner, labels: [] };
const review = { id: 1, state: 'COMMENTED', commit_id: head, submitted_at: '2026-12-01T10:00:00Z',
  user: { type: 'Bot', login: 'headgate-code-reviewer[bot]' } };
const time = '2026-12-01T10:01:00Z';
const command = { id: 10, node_id: 'IC_10', user: owner, author_association: 'OWNER', performed_via_github_app: null,
  body: `/headgate approve ${head}`, created_at: time, updated_at: time };
const proof = { id: command.node_id, lastEditedAt: null };
const options = { env: {}, canApprove: login => login === owner.login, graphql: () => ({ data: { node: proof } }), comments: n => {
  assert.equal(n, pr.number);
  return [command];
} };

test('only the latest valid owner command enters the authorization snapshot', () => {
  const earlier = '2026-12-01T10:00:30Z';
  const lookups = [];
  const result = snapshot(pr, [pr], [review], { ...options, graphql: (_, variables) => {
    lookups.push(variables);
    return options.graphql();
  }, comments: () => [command, { ...command, id: 9, node_id: 'IC_9' },
    { ...command, id: 11, node_id: 'IC_11', created_at: earlier, updated_at: earlier },
    { ...command, id: 12, node_id: 'IC_12', body: 'thanks' }] });
  assert.deepEqual(lookups, [{ id: command.node_id }]);
  assert.deepEqual(result.ownerApproval, { id: 10, login: owner.login, head, created_at: time });
  assert.equal(result.canApprove(owner.login), true);
  for (const patch of [{ body: command.body + '\n' }, { body: `/headgate approve ${'b'.repeat(40)}` },
    { body: command.body.slice(0, -1) }, { author_association: 'COLLABORATOR' }, { id: 0 }, { node_id: undefined },
    { user: { ...owner, type: 'Bot' } }, { user: { ...owner, login: 'other' } }, { user: { ...owner, id: 2 } },
    { user: { ...owner, id: undefined } }, { performed_via_github_app: { id: 1 } },
    { created_at: 'invalid', updated_at: 'invalid' }, { updated_at: '2026-12-01T10:02:00Z' }]) {
    assert.equal(snapshot(pr, [pr], [review], { ...options,
      comments: () => [{ ...command, ...patch }] }).ownerApproval, null, JSON.stringify(patch));
  }
});

test('owner signoff requires positive proof of no edits, including same-second edits', () => {
  const signed = snapshot(pr, [pr], [review], options);
  const gate = { target_url: `?headgate=${signed.stamp}` };
  const targets = opts => replayTargets([pr], () => [review], () => gate, opts);
  for (const response of [
    { data: { node: { ...proof, lastEditedAt: time } } },
    { data: { node: { id: command.node_id } } },
    { data: { node: { ...proof, id: 'IC_other' } } },
    { data: { node: null } },
    { data: { node: proof }, errors: [{ message: 'partial response' }] },
  ]) {
    const opts = { ...options, graphql: () => response };
    assert.equal(snapshot(pr, [pr], [review], opts).ownerApproval, null);
    assert.deepEqual(targets(opts), ['7']);
  }
  assert.deepEqual(targets({ ...options, graphql: () => { throw Error('unavailable'); } }), ['7']);
  assert.deepEqual(targets({ ...options, comments: () => [{ ...command, node_id: 'IC_other' }],
    graphql: () => ({ data: { node: { ...proof, id: 'IC_other' } } }) }), ['7']);
});

test('ineligible PRs and reviews never fetch owner comments', () => {
  const check = (p, reviews = [review], pulls = [p]) => assert.equal(snapshot(p, pulls, reviews,
    { ...options, comments: () => assert.fail('unexpected comments lookup') }).ownerApproval, null);
  for (const patch of [{ private: false }, { full_name: 'HeyBackRibs/other' },
    { owner: { ...owner, type: 'Organization' } }, { owner: { ...owner, id: undefined } }]) {
    check({ ...pr, base: { repo: { ...repo, ...patch } } });
  }
  for (const user of [{ ...owner, login: 'other' }, { ...owner, id: 2 }, { ...owner, id: undefined }]) {
    check({ ...pr, user });
  }
  check(pr, [review], [pr, { ...pr, number: 8 }]);
  check(pr, [{ ...review, commit_id: 'b'.repeat(40) }]);
  check(pr, [{ ...review, user: owner }]);
  check(pr, [{ ...review, id: 2, state: 'DISMISSED' }, review]);
});

test('replay detects new, edited, deleted and revoked owner signoff without head or review changes', () => {
  const status = opts => ({ target_url: `?headgate=${snapshot(pr, [pr], [review], opts).stamp}` });
  const targets = (gate, opts, p = pr) => replayTargets([p], () => [review], () => gate, opts);
  const empty = { ...options, comments: () => [] };
  assert.deepEqual(targets(status(empty), options), ['7']);
  const signed = status(options);
  assert.deepEqual(targets(signed, options), []);
  assert.deepEqual(targets(signed, empty), ['7']);
  assert.deepEqual(targets(signed, { ...options, comments: () => [{ ...command, updated_at: '2026-12-01T10:02:00Z' }] }), ['7']);
  assert.deepEqual(targets(signed, { ...options, canApprove: () => false }), ['7']);
  assert.deepEqual(targets(signed, options, { ...pr, base: { repo: { ...repo, private: false } } }), ['7']);
});
