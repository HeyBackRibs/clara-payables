import {
  ApiError, cancelBatch, confirmApproval, getApproval, getApprovals, invalidateApproval, origin, reconcileApproval,
  rejectApproval, requestApprovalCode, retryBatch,
} from '../src/api';

const base = `${origin}/api/demo/v1`;
const workspace_id = 'a'.repeat(32);
const batch = { kind: 'batch', id: 'batch-1' } as const;
const payment = { kind: 'payment', id: 'payment-2' } as const;
const common = {
  viewer_user_id: 'signer-1', viewer_email: 'signer@example.com', viewer_role: 'approver',
  approval_rule: 'one_approver', requester_email: 'requester@example.com', approver_email: 'signer@example.com',
  requested_date: '2026-12-23', status: 'PENDING_APPROVAL', is_scheduled: true,
  execution_enabled: true, schedule_enabled: true, schedule_paused: false, locked: false,
};
const terms = {
  payee_name: 'Supplier', payee_document: '00000000000004', due_date: '2026-12-21',
  principal_centavos: '9007199254740992', fine_centavos: '0', interest_centavos: '1',
  amount_centavos: '9007199254740993', status: common.status, rejection_code: null,
};
const item = { ...terms, bill_id: 'bill-a', effective_due_date: terms.due_date };
const second = { ...item, bill_id: 'bill-b', principal_centavos: '6', amount_centavos: '7' };
const run = {
  ...common, batch_id: batch.id, invalidated: false, effective_settlement_date: '2026-12-24',
  week_start: '2026-12-21', can_retry: false,
  total_centavos: '9007199254741000', paid_centavos: null, items: [item, second],
};
const owner = { viewer_role: 'operator', viewer_user_id: 'owner-1', viewer_email: common.requester_email };
const cancel_scope = 'a1'.repeat(32);
const pending = { ...run, ...owner, cancel_scope };
const scheduled = { ...pending, status: 'SCHEDULED', items: run.items.map(row => ({ ...row, status: 'SCHEDULED' })) };
const processing = { ...pending, status: 'PROCESSING',
  items: [{ ...item, status: 'FAILED' }, { ...second, status: 'RETRY_SCHEDULED' }] };
const canceled = { ...run, ...owner, status: 'CANCELED', items: run.items.map(row => ({ ...row, status: 'CANCELED' })) };
const draft = { ...run, ...owner, status: 'DRAFT', submission_code_active: false,
  items: run.items.map(row => ({ ...row, status: 'DRAFT' })) };
const single = {
  ...common, ...terms, payment_id: payment.id, rail: 'boleto', quote_id: 'quote-1', settlement_date: '2026-12-24',
};
const otp = { challenge_id: 'challenge-1', mock_code: '01234', expires_at_sp: '2026-12-23T12:02:00-03:00' };
const summary = {
  requester_email: common.requester_email, effective_settlement_date: run.effective_settlement_date,
  total_centavos: run.total_centavos, item_count: 2,
};
const task = { ...summary, kind: 'batch', batch_id: batch.id };
const inbox = { workspace_id, signer_user_id: 'signer-1', signer_email: common.approver_email };

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => {
  jest.restoreAllMocks();
});

test('loads one task per decision and strips unneeded fields', async () => {
  const one = { ...summary, item_count: 1, total_centavos: single.amount_centavos };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...inbox, approvals: [{ ...task, items: run.items }, { ...one, kind: 'payment', payment_id: payment.id }],
  }));
  await expect(getApprovals(new AbortController().signal)).resolves.toEqual({
    ...inbox, approvals: [{ ...batch, ...summary }, { ...payment, ...one }],
  });
  expect(fetch).toHaveBeenCalledWith(`${base}/approvals`, expect.objectContaining({ method: 'GET', credentials: 'include' }));
});

test.each([
  { approvals: [task, task] }, { approvals: [{ ...task, kind: 'payment', payment_id: payment.id }] },
  { approvals: [{ ...task, batch_id: '../other' }] }, { approvals: [{ ...task, item_count: 0 }] },
  { approvals: [{ ...task, total_centavos: 100 }] }, { approvals: [{ ...task, kind: 'bill' }] },
  { approvals: [], workspace_id: 'bad' },
  { approvals: [], signer_user_id: undefined }, { approvals: [], signer_email: undefined },
  { approvals: [], signer_user_id: ' ' }, { approvals: [], signer_email: null },
])('rejects malformed task lists: %j', async invalid => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...inbox, ...invalid }));
  await expect(getApprovals(new AbortController().signal)).rejects.toThrow(TypeError);
});

test('normalizes a single review without retaining private fields or the mock code', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...single, ...otp, registry_key: 'private' }));
  await expect(getApproval(payment)).resolves.toEqual({
    ...common, ...payment, quote_id: single.quote_id, invalidated: false, total_centavos: terms.amount_centavos,
    can_retry: false, week_start: null,
    paid_centavos: null, effective_settlement_date: single.settlement_date,
    items: [{ ...terms, id: payment.id, effective_due_date: null }],
  });
});

test('a legacy payment with unknown charges can be rejected but cannot request a code', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...single, quote_id: null, fine_centavos: null, interest_centavos: null, payee_name: null,
  })).mockResolvedValueOnce(json({ payment_id: payment.id, status: 'REJECTED', schedule_paused: false }));
  const review = await getApproval(payment);
  expect(review.items[0]).toMatchObject({ fine_centavos: null, interest_centavos: null, payee_name: null });
  await expect(requestApprovalCode('token', review)).rejects.toThrow(TypeError);
  await rejectApproval('token', payment, 'OTHER');
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenLastCalledWith(`${base}/payments/${payment.id}/reject`, expect.objectContaining({
    body: JSON.stringify({ reason: 'OTHER' }),
  }));
});

test.each([
  { payment_id: 'another' }, { rail: 'pix' }, { approval_rule: 'none' }, { quote_id: '../id' },
  owner, { viewer_email: 'other@example.com' }, { status: 'DRAFT' },
  { requester_email: common.approver_email }, { settlement_date: '2026-12-22' }, { locked: 'false' },
  { fine_centavos: null, interest_centavos: null }, { quote_id: null, fine_centavos: null },
  { amount_centavos: '9007199254740992' }, { status: 'SETTLED' },
])('rejects a malformed payment review: %j', async invalid => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...single, ...invalid }));
  await expect(getApproval(payment)).rejects.toThrow(TypeError);
});

test.each([
  { batch_id: 'another' }, { status: 'PAID' }, { invalidated: 0 }, { is_scheduled: 'true' },
  { week_start: '2026-12-22' }, { can_retry: true }, { can_retry: 'false' },
  { viewer_role: 'operator' }, { viewer_user_id: '' }, { viewer_email: common.requester_email },
  { ...draft, viewer_email: common.approver_email }, { status: 'DRAFT', items: draft.items },
  { ...draft, submission_code_active: 'false' }, { ...draft, submission_code_active: undefined },
  { ...draft, items: [draft.items[0], second] }, { ...draft, total_centavos: null },
  { ...draft, items: [{ ...draft.items[0], rejection_code: 'REGISTRY_TIMEOUT' }, draft.items[1]] },
  { ...owner, approval_rule: 'none', approver_email: null },
  { total_centavos: '9007199254740999' }, { paid_centavos: '7' }, { items: [] },
  { items: [item, { ...second, bill_id: item.bill_id }] }, { items: [item, { ...second, status: 'UNKNOWN' }] },
  { items: [item, { ...second, fine_centavos: null, interest_centavos: null }] },
  { items: [{ ...item, interest_centavos: '0' }, second] },
  { items: [item, { ...second, effective_due_date: undefined }] },
  { items: [item, { ...second, effective_due_date: null }] },
  { items: [item, { ...second, effective_due_date: '2026-12-22T00:00:00Z' }] },
  { items: [item, { ...second, effective_due_date: '2026-12-20' }] },
  { items: [item, { ...second, effective_due_date: '2026-12-25' }] },
])('rejects a malformed batch review: %j', async invalid => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...run, ...invalid }));
  await expect(getApproval(batch)).rejects.toThrow(TypeError);
});

test('retains provider grace dates and the printed due date for early settlement', async () => {
  const early = {
    ...second, due_date: '2026-12-28', effective_due_date: '2026-12-28', principal_centavos: '7', interest_centavos: '0',
  };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...run, items: [{ ...item, effective_due_date: '2026-12-22' }, early],
  }));
  expect((await getApproval(batch)).items.map(row => row.effective_due_date)).toEqual(['2026-12-22', '2026-12-28']);
});

test.each([
  ['2026-12-26', '2026-12-28'], ['2026-12-28', '2026-12-26'],
])('binds an early Saturday boleto to the reviewed effective date %s', async (effective_due_date, changed) => {
  const early = {
    ...item, due_date: '2026-12-26', effective_due_date, principal_centavos: '10001',
    fine_centavos: '0', interest_centavos: '0', amount_centavos: '10001',
  };
  const review = { ...run, total_centavos: '10008', items: [early, second] };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review))
    .mockResolvedValueOnce(json({ ...review, ...otp }))
    .mockResolvedValueOnce(json({ ...review, ...otp, items: [{ ...early, effective_due_date: changed }, second] }));
  const detail = await getApproval(batch);
  expect(detail.items[0]).toMatchObject({ due_date: early.due_date, effective_due_date });
  await expect(requestApprovalCode('token', detail)).resolves.toEqual(otp);
  await expect(requestApprovalCode('token', detail)).rejects.toThrow(TypeError);
});

test('counts a reversal in paid before reversals and keeps the refusal alongside it', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...run, status: 'PARTIALLY_SETTLED', paid_centavos: item.amount_centavos,
    items: [{ ...item, status: 'REVERSED' }, { ...second, status: 'FAILED', rejection_code: 'INVALID_PAYEE_DATA' }],
  }));
  const review = await getApproval(batch);
  expect(review.paid_centavos).toBe(item.amount_centavos);
  expect(review.items).toMatchObject([
    { id: item.bill_id, status: 'REVERSED' }, { id: second.bill_id, status: 'FAILED', rejection_code: 'INVALID_PAYEE_DATA' },
  ]);
});

test.each([
  { viewer_user_id: 'signer-2' }, { viewer_email: 'other@example.com' },
  { approver_email: 'other@example.com' }, { requester_email: 'other@example.com' }, { schedule_paused: true },
  { execution_enabled: false }, { schedule_enabled: false }, { is_scheduled: false }, { invalidated: true },
  { requested_date: '2026-12-22' }, { effective_settlement_date: '2026-12-25' }, { locked: true },
  { items: [item, { ...second, bill_id: 'bill-c' }] }, { items: [item, { ...second, payee_document: '123' }] },
  { items: [{ ...item, fine_centavos: '1', interest_centavos: '0' }, second] },
  { items: [item, { ...second, effective_due_date: '2026-12-22' }] },
  { mock_code: '1234' }, { expires_at_sp: 'never' }, { challenge_id: '' },
])('withholds the code when batch terms drift or the challenge is invalid: %j', async changed => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(run)).mockResolvedValueOnce(json({ ...run, ...otp, ...changed }));
  await expect(requestApprovalCode('token', await getApproval(batch))).rejects.toThrow(TypeError);
});

test('treats switching to an admin session during review or code issuance as access denied', async () => {
  const admin = { ...run, viewer_role: 'admin', viewer_email: 'admin@example.com', viewer_user_id: 'admin-1' };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(admin)).mockResolvedValueOnce(json(run))
    .mockResolvedValueOnce(json({ ...admin, ...otp }));
  await expect(getApproval(batch)).rejects.toMatchObject({ status: 403 });
  await expect(requestApprovalCode('token', await getApproval(batch))).rejects.toMatchObject({ status: 403 });
});

test('withholds a payment code bound to a different quote for the same price', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(single))
    .mockResolvedValueOnce(json({ ...single, ...otp, quote_id: 'quote-2' }));
  await expect(requestApprovalCode('token', await getApproval(payment))).rejects.toThrow(TypeError);
});

test.each([
  { target: batch, review: run, path: `/batches/${batch.id}`, codeBody: { action: 'approve' } },
  { target: payment, review: single, path: `/payments/${payment.id}`, codeBody: { action: 'approve', quote_id: single.quote_id } },
])('uses signer-only bodies and the original $path for every decision', async ({ target, review, path, codeBody }) => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review))
    .mockResolvedValueOnce(json({ ...review, ...otp })).mockImplementation(async () => json(review));
  const detail = await getApproval(target);
  await expect(requestApprovalCode('csrf', detail)).resolves.toEqual(otp);
  await confirmApproval('csrf', target, otp.challenge_id, otp.mock_code);
  await invalidateApproval('csrf', target, otp.challenge_id);
  await rejectApproval('csrf', target, 'DUPLICATE');
  await reconcileApproval('csrf', target);
  const post = (suffix: string, body: object) => [`${base}${path}/${suffix}`, expect.objectContaining({
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' },
    body: JSON.stringify(body),
  })];
  expect(fetch.mock.calls).toEqual([
    [`${base}${path}${target.kind === 'payment' ? '/approval' : ''}`, expect.objectContaining({ method: 'GET' })],
    post('code', codeBody), post('confirm', { action: 'approve', challenge_id: otp.challenge_id, code: otp.mock_code }),
    post('invalidate', { challenge_id: otp.challenge_id }), post('reject', { reason: 'DUPLICATE' }), post('reconcile', {}),
  ]);
});

test('rejects mismatched receipts, lockouts and lost responses without replaying decisions', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...single, payment_id: 'other' }))
    .mockResolvedValueOnce(json({ error: 'OTP_LOCKED', message: 'Locked' }, 423))
    .mockRejectedValueOnce(new Error('offline'));
  const confirm = () => confirmApproval('token', payment, otp.challenge_id, otp.mock_code);
  await expect(confirm()).rejects.toThrow(TypeError);
  await expect(confirm()).rejects.toMatchObject(new ApiError(423, 'OTP_LOCKED', 'Locked'));
  await expect(confirm()).rejects.toThrow('offline');
  expect(fetch).toHaveBeenCalledTimes(3);
});

test.each([
  { approval_rule: 'one_approver', approver_email: common.approver_email },
  { approval_rule: 'none', approver_email: null },
])('uses the owner submit intent for $approval_rule and no client terms', async policy => {
  const review = { ...draft, ...policy };
  const scheduled = { ...review, status: 'SCHEDULED', items: review.items.map(row => ({ ...row, status: 'SCHEDULED' })) };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review))
    .mockResolvedValueOnce(json({ ...review, ...otp })).mockResolvedValueOnce(json(review))
    .mockResolvedValueOnce(json(policy.approval_rule === 'none' ? scheduled : { ...run, ...owner }));
  const detail = await getApproval(batch);
  expect(detail).toMatchObject({ ...policy, ...owner, status: 'DRAFT', week_start: run.week_start, can_retry: false });
  await expect(requestApprovalCode('csrf', detail)).resolves.toEqual(otp);
  await invalidateApproval('csrf', batch, otp.challenge_id);
  await confirmApproval('csrf', batch, otp.challenge_id, otp.mock_code, 'submit');
  const post = (op: string, body: object) => [`${base}/batches/${batch.id}/${op}`, expect.objectContaining({
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' }, body: JSON.stringify(body),
  })];
  expect(fetch.mock.calls.slice(1)).toEqual([
    post('code', { action: 'submit' }), post('invalidate', { challenge_id: otp.challenge_id }),
    post('confirm', { action: 'submit', challenge_id: otp.challenge_id, code: otp.mock_code }),
  ]);
});

test.each([
  { approval_rule: 'none', approver_email: null }, { week_start: '2026-12-14' }, { viewer_user_id: 'owner-2' },
  { schedule_enabled: false }, { is_scheduled: false }, { effective_settlement_date: '2026-12-25' },
  { items: [{ ...draft.items[0], payee_name: 'Other' }, draft.items[1]] },
])('withholds the submit code when reviewed terms change: %j', async change => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(draft))
    .mockResolvedValueOnce(json({ ...draft, ...otp, ...change }));
  await expect(requestApprovalCode('csrf', await getApproval(batch))).rejects.toThrow(TypeError);
});

test.each([
  pending, { ...draft, execution_enabled: false }, { ...draft, schedule_enabled: false },
  { ...draft, schedule_paused: true }, { ...draft, invalidated: true }, { ...draft, locked: true },
])('does not request a code on unavailable owner reviews: $status', async review => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review));
  await expect(requestApprovalCode('csrf', await getApproval(batch))).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test.each([pending, scheduled, processing])('requires a lowercase digest on owner $status reviews', async review => {
  const fetch = jest.spyOn(globalThis, 'fetch');
  for (const invalid of [undefined, null, 123, 'f'.repeat(63), 'g'.repeat(64), cancel_scope.toUpperCase()]) {
    fetch.mockResolvedValueOnce(json({ ...review, cancel_scope: invalid }));
    await expect(getApproval(batch)).rejects.toThrow(TypeError);
  }
});

test.each([run, draft, { ...processing, is_scheduled: false },
  { ...processing, items: processing.items.map(row => ({ ...row, status: 'FAILED' })) },
])('does not accept cancellation on a $viewer_role $status review without eligible work', async review => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...review, cancel_scope }));
  const detail = await getApproval(batch);
  expect(detail.cancel_scope).toBeUndefined();
  await expect(cancelBatch('token', { ...detail, cancel_scope })).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test.each([pending, scheduled])('sends only the reviewed scope to cancel the entire $status batch', async review => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review)).mockResolvedValueOnce(json(canceled));
  const detail = await getApproval(batch);
  await expect(cancelBatch('csrf', { ...detail, cancel_scope: undefined })).rejects.toThrow(TypeError);
  await expect(cancelBatch('csrf', { ...detail, id: '../other' })).rejects.toThrow(TypeError);
  await cancelBatch('csrf', detail);
  expect(fetch).toHaveBeenCalledTimes(2);
  expect(fetch).toHaveBeenLastCalledWith(`${base}/batches/${batch.id}/cancel`, expect.objectContaining({
    method: 'POST', credentials: 'include', body: JSON.stringify({ cancel_scope }),
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'csrf' },
  }));
});

test.each([
  { batch_id: 'another' }, { viewer_user_id: 'other' }, { status: 'PROCESSING' },
  { items: [canceled.items[0], second] },
  { items: [canceled.items[0], { ...canceled.items[1], bill_id: 'different' }] },
])('rejects mismatched whole-batch cancellation results: %j', async change => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(pending)).mockResolvedValueOnce(json({ ...canceled, ...change }));
  await expect(cancelBatch('csrf', await getApproval(batch))).rejects.toThrow(TypeError);
});

test('accepts canceled retries alongside an earlier cancellation regardless of member order', async () => {
  const review = { ...processing, items: [canceled.items[0], processing.items[1]] };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(review))
    .mockResolvedValueOnce(json({ ...canceled, status: 'FAILED', items: [...canceled.items].reverse() }));
  await cancelBatch('csrf', await getApproval(batch));
});

test.each([
  [canceled.items[0], processing.items[1]], canceled.items,
])('rejects cancellation of the wrong or additional retry members: %j', async (first, last) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(processing))
    .mockResolvedValueOnce(json({ ...canceled, status: 'FAILED', items: [first, last] }));
  await expect(cancelBatch('csrf', await getApproval(batch))).rejects.toThrow(TypeError);
});

test('failed-item retry sends no client selections or payment instructions', async () => {
  const failed = {
    ...run, ...owner, status: 'PARTIALLY_SETTLED', paid_centavos: item.amount_centavos, can_retry: true,
    items: [{ ...item, status: 'PAID' }, { ...second, status: 'FAILED', rejection_code: 'INVALID_PAYEE_DATA' }],
  };
  const retry = { week_start: run.week_start, batch_id: 'retry-2' };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(failed))
    .mockResolvedValueOnce(json({ ...retry, status: 'DRAFT', internal: true }));
  await expect(getApproval(batch)).resolves.toMatchObject({ can_retry: true });
  await expect(retryBatch('csrf', batch.id)).resolves.toEqual(retry);
  expect(fetch.mock.calls.slice(1)).toEqual([
    [`${base}/batches/${batch.id}/retry`, expect.objectContaining({ method: 'POST', body: '{}', credentials: 'include' })],
  ]);
});

test('rejects unrelated retry responses', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(draft))
    .mockResolvedValueOnce(json({ ...draft, batch_id: '../other' })).mockResolvedValueOnce(json({ ...run, batch_id: 'other' }));
  for (let i = 0; i < 3; i++) await expect(retryBatch('token', batch.id)).rejects.toThrow(TypeError);
});

test('blocks invalid paths and challenges before sending', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch');
  await expect(getApproval({ ...batch, id: '../other' })).rejects.toThrow(TypeError);
  await expect(confirmApproval('token', payment, '', '12345')).rejects.toThrow(TypeError);
  await expect(confirmApproval('token', payment, otp.challenge_id, '1234')).rejects.toThrow(TypeError);
  await expect(confirmApproval('token', payment, otp.challenge_id, '12345', 'submit')).rejects.toThrow(TypeError);
  await expect(retryBatch('token', '../other')).rejects.toThrow(TypeError);
  expect(fetch).not.toHaveBeenCalled();
});
