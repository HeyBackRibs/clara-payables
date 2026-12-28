import { Platform } from 'react-native';
import {
  ApiError, fundAccount, getAccount, getDashboard, getFundingReceipt, getSession, searchPayments, signIn, signOut,
} from '../src/api';

const base = Platform.OS === 'android'
  ? 'http://10.0.2.2:8003/api/demo/v1'
  : 'http://127.0.0.1:8003/api/demo/v1';
const account = {
  posted_balance_centavos: '9007199254760993',
  active_holds_centavos: '10210',
  available_balance_centavos: '9007199254750783',
};
const row = {
  payment_id: 'payment-1', payee_name: null, status: 'SCHEDULED', schedule_paused: true,
  amount_centavos: '9007199254740993', due_date: '2026-12-24',
};
const payments = {
  counts: { overview: 1, pending: 0, drafts: 0 },
  sent_centavos: row.amount_centavos, pending_centavos: '0', payments: [row],
};

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), {
    status, headers: { 'Content-Type': 'application/json; charset=utf-8' },
  });
}

afterEach(() => {
  jest.restoreAllMocks();
});

test('uses the cookie jar and the current CSRF token on every POST', async () => {
  const credentials = { role: 'approver', email: ' approver@clara.test ', password: 'demo' } as const;
  const user = { user_id: 'id', role: credentials.role, email: 'approver@clara.test', company_name: 'Atlas' };
  const fetch = jest.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(json({ csrf_token: 'after', user }))
    .mockResolvedValueOnce(json({ user: null }));

  const session = await signIn('before', credentials);
  expect(session.user).toEqual(user);
  await signOut(session.csrf_token);
  expect(fetch.mock.calls).toEqual([
    [`${base}/login`, expect.objectContaining({
      method: 'POST', credentials: 'include', body: JSON.stringify(credentials),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'before' },
    })],
    [`${base}/logout`, expect.objectContaining({
      method: 'POST', credentials: 'include', body: '{}',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'after' },
    })],
  ]);
});

test('rejects a different actor with the selected role', async () => {
  const credentials = { role: 'approver', email: 'approver@clara.test', password: 'demo' } as const;
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    csrf_token: 'after',
    user: { user_id: 'id', role: credentials.role, email: 'other@clara.test', company_name: 'Atlas' },
  }));
  await expect(signIn('before', credentials)).rejects.toThrow(TypeError);
});

test('loads one snapshot with exact centavos and pause state without caching unneeded details', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    account: { ...account, entries: [] },
    payments: { ...payments, payments: [{ ...row, payee_document: '123' }] },
  }));
  await expect(getDashboard('current', new AbortController().signal)).resolves.toEqual({ account, payments });
  expect(fetch.mock.calls).toEqual([
    [`${base}/dashboard`, expect.objectContaining({
      method: 'POST', credentials: 'include', body: '{}',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'current' },
    })],
  ]);
});

test.each([
  { pending_centavos: 0 },
  { sent_centavos: '0.25' },
  { counts: { ...payments.counts, pending: -1 } },
  { payments: [{ ...row, amount_centavos: '1e3' }] },
  { payments: [{ ...row, due_date: '2026-02-30' }] },
  { payments: [{ ...row, schedule_paused: 'false' }] },
  { payments: [{ ...row, schedule_paused: undefined }] },
  { payments: [row, row, row, row] },
])('rejects the whole dashboard on malformed payment data: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ account, payments: { ...payments, ...invalid } }));
  await expect(getDashboard('token', new AbortController().signal)).rejects.toThrow(TypeError);
});

test('rejects the whole dashboard on inconsistent account balances', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    account: { ...account, posted_balance_centavos: '9007199254760992' }, payments,
  }));
  await expect(getDashboard('token', new AbortController().signal)).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test.each([401, 403, 500])('propagates dashboard errors (%i) without retrying or exposing server text', async (status) => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ message: 'private' }, status));
  const result = getDashboard('token', new AbortController().signal);
  await expect(result).rejects.toBeInstanceOf(ApiError);
  await expect(result).rejects.toMatchObject({ status, message: expect.not.stringContaining('private') });
  expect(fetch).toHaveBeenCalledTimes(1);
});

test('rejects HTML and incomplete session bootstrap data', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response('<html>'))
    .mockResolvedValueOnce(json({ csrf_token: 'token', user: null, presets: {} }));
  const { signal } = new AbortController();
  await expect(getSession(signal)).rejects.toThrow(TypeError);
  await expect(getSession(signal)).rejects.toThrow(TypeError);
});

test('cancels active requests and never replays a disconnected login', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch')
    .mockRejectedValueOnce(new Error('cancelled'))
    .mockRejectedValueOnce(new TypeError('offline'));
  const controller = new AbortController();
  const session = getSession(controller.signal);
  controller.abort();
  expect(fetch.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
  await expect(session).rejects.toThrow('cancelled');
  await expect(signIn('token', { role: 'admin', email: 'admin@clara.test', password: 'demo' }))
    .rejects.toThrow('offline');
  expect(fetch).toHaveBeenCalledTimes(2);
});

const entry = {
  entry_id: 'credit', entry_type: 'FUNDING', payment_id: null,
  amount_centavos: row.amount_centavos, created_at_sp: '2026-12-23T22:00:00.123456-03:00',
};
const ledger = { ...account, workspace_id: 'a'.repeat(32), entries: [entry] };

test('reads exact ledger and workspace data without retaining private fields', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...ledger, entries: [{ ...entry, registry_key: 'hidden' }],
  }));
  await expect(getAccount(new AbortController().signal)).resolves.toEqual(ledger);
  expect(fetch).toHaveBeenCalledWith(`${base}/account`, expect.objectContaining({
    method: 'GET', credentials: 'include',
  }));
});

test.each([
  { workspace_id: 'not-a-workspace' },
  { active_holds_centavos: '10211' },
  { entries: [{ ...entry, entry_type: 'UNKNOWN' }] },
  { entries: [{ ...entry, entry_type: 'DEBIT' }] },
  { entries: [{ ...entry, payment_id: row.payment_id }] },
  { entries: [{ ...entry, amount_centavos: 100 }] },
  { entries: [{ ...entry, created_at_sp: '2026-02-29T09:00:00-03:00' }] },
  { entries: [{ ...entry, created_at_sp: '2026-12-24T24:00:00-03:00' }] },
  { entries: [{ ...entry, created_at_sp: '2026-12-24T09:00:00' }] },
])('rejects invalid account or ledger data: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...ledger, ...invalid }));
  await expect(getAccount(new AbortController().signal)).rejects.toThrow(TypeError);
});

const context = { workspace_id: ledger.workspace_id, schedule_enabled: true };
const detail = {
  ...row, payee_document: '00000000000004', source: 'typed', entry_channel: 'web',
  draft_id: 'legacy-draft', requester_user_id: 'operator', designated_approver_id: 'approver', has_quote: true,
  batch_id: null, effective_settlement_date: '2026-12-24', is_scheduled: true, rejection_code: null,
};

test('sends only search filters in the POST body and retains only public row fields and counts', async () => {
  const filters = {
    tab: 'overview', q: 'São Bento', status: 'SCHEDULED', due_from: '2026-12-01', due_to: '2026-12-31',
  } as const;
  const input = { ...filters, company_id: 'ignored', registry_key: 'ignored' };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...context, ...payments, payments: [{ ...detail, rail: 'boleto', registry_key: 'ignored' }],
  })).mockResolvedValueOnce(json({ ...context, counts: payments.counts, payments: [] }));
  const { signal } = new AbortController();
  await expect(searchPayments('token', input, signal)).resolves.toEqual({
    ...context, counts: payments.counts, payments: [detail],
  });
  await searchPayments('token', { tab: 'drafts' }, signal);
  expect(fetch.mock.calls).toEqual([
    [`${base}/payments/search`, expect.objectContaining({
      method: 'POST', credentials: 'include', body: JSON.stringify(filters),
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'token' },
    })],
    [`${base}/payments/search`, expect.objectContaining({ body: '{"tab":"drafts"}' })],
  ]);
});

test.each([
  { rail: 'pix' }, { status: 'SETTLED' }, { entry_channel: 'unknown' }, { is_scheduled: 'false' },
  { batch_id: 0 }, { rejection_code: undefined }, { payee_document: null },
  { draft_id: 1 }, { requester_user_id: '' }, { designated_approver_id: '../other' }, { has_quote: 'false' },
  { effective_settlement_date: '2026-04-31' }, { amount_centavos: '0.01' },
])('rejects malformed payment results: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...context, ...payments, payments: [{ ...detail, rail: 'boleto', ...invalid }],
  }));
  await expect(searchPayments('token', { tab: 'overview' }, new AbortController().signal)).rejects.toThrow(TypeError);
});

test.each([{ workspace_id: 'invalid' }, { schedule_enabled: 1 }])('rejects malformed search context: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...context, ...invalid, counts: payments.counts, payments: [] }));
  await expect(searchPayments('token', { tab: 'overview' }, new AbortController().signal)).rejects.toThrow(TypeError);
});

const request_id = '12345678-1234-4321-8123-123456789abc';
const receipt = { request_id, action: 'fund', applied: true };

test.each([{ amount_centavos: '20000' }, { amount_centavos: '50000' }, { already_applied: true }])(
  'accepts a verified funding result (%j) and reads the original receipt without another POST',
  async (result) => {
    const fetch = jest.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(json({ ...receipt, ...result }))
      .mockResolvedValueOnce(json(receipt));
    await fundAccount('token', request_id);
    await getFundingReceipt(request_id);
    expect(fetch.mock.calls).toEqual([
      [`${base}/demo/fund`, expect.objectContaining({
        method: 'POST', credentials: 'include', body: JSON.stringify({ request_id }),
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'token' },
      })],
      [`${base}/requests/${request_id}`, expect.objectContaining({ method: 'GET', credentials: 'include' })],
    ]);
  },
);

test.each([
  {}, { amount_centavos: '19999' }, { amount_centavos: '50001' }, { amount_centavos: 20000 },
  { already_applied: false }, { already_applied: true, amount_centavos: '25000' },
  { already_applied: true, action: 'ingest' }, { applied: false, amount_centavos: '25000' },
  { request_id: 'other', amount_centavos: '25000' },
])('rejects ambiguous or mismatched funding results without retry: %j', async (result) => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...receipt, ...result }));
  await expect(fundAccount('token', request_id)).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test.each([
  { action: 'ingest' }, { request_id: 'other' }, { applied: 'true' },
  { already_applied: true }, { amount_centavos: '25000' },
])('requires a matching receipt only: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...receipt, ...invalid }));
  await expect(getFundingReceipt(request_id)).rejects.toThrow(TypeError);
});

test.each([`../${request_id}`, request_id.replace('-4321-', '-1321-'), request_id.replace('-8123-', '-0123-')])(
  'blocks invalid funding IDs before sending: %s', async (id) => {
    const fetch = jest.spyOn(globalThis, 'fetch');
    await expect(getFundingReceipt(id)).rejects.toThrow(TypeError);
    await expect(fundAccount('token', id)).rejects.toThrow(TypeError);
    expect(fetch).not.toHaveBeenCalled();
  },
);

test('propagates an interrupted credit and a missing receipt without replay', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch')
    .mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(json({ message: 'private' }, 404));
  await expect(fundAccount('token', request_id)).rejects.toThrow('offline');
  await expect(getFundingReceipt(request_id)).rejects.toMatchObject({ status: 404 });
  expect(fetch).toHaveBeenCalledTimes(2);
});
