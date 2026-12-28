import {
  cancelDraft, cancelPayment, confirmPayment, createDraft, draftReceipt, invalidateCode, issueCode,
  loadDraft, lookupBoleto, origin, paymentStatusById, quoteDraft, reconcilePayment, saveDraft, uploadBoleto,
  type Challenge, type Quote,
} from '../src/api';

const base = `${origin}/api/demo/v1`;
const request_id = '12345678-1234-4321-8123-123456789abc';
const draft_id = 'legacy-draft-1';
const payment_id = 'payment-1';
const payment_code = '00190000330000000000000000000000116700000001999';
const variable = '00190000330000000000000000000000900000000000000';
const supplier = { payee_name: 'São Bento', payee_document: '99000001000101', due_date: '2026-12-24' };
const bill = { ...supplier, amount_centavos: '1999' };
const saved = { draft_id, payment_id, payment_code, expense_details: '', bill };
const timing = { timing: 'schedule', settlement_date: '2026-12-25' } as const;
const terms = {
  ...supplier, payment_id, quote_id: 'quote-1', is_scheduled: true, settlement_date: '2026-12-28',
  principal_centavos: '1999', fine_centavos: '40', interest_centavos: '4',
};
const quote: Quote = {
  ...terms, effective_due_date: supplier.due_date, requested_date: timing.settlement_date,
  cutoff_rolled: true, quote_centavos: '2043', interest_days: 4, days_late: 4,
};
const challenge: Challenge = {
  ...terms, amount_centavos: '2043', challenge_id: 'challenge-1', mock_code: '01234',
  expires_at_sp: '2026-12-23T09:02:00-03:00', approval_rule: 'one_approver',
  approver_email: 'approver@clara.test', execution_enabled: true, schedule_enabled: true, schedule_paused: false,
};
const issued = { ...challenge, rail: 'boleto', status: 'DRAFT' };

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } });
}

afterEach(() => { jest.restoreAllMocks(); });

test('recovers the original draft by request ID without replaying creation or retaining private fields', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValueOnce(json({ request_id, action: 'start', applied: true, draft_id }))
    .mockResolvedValueOnce(json({ ...saved, status: 'DRAFT', registry_key: 'private' }));
  await expect(createDraft('csrf', request_id)).rejects.toThrow('offline');
  await expect(draftReceipt(request_id)).resolves.toBe(draft_id);
  await expect(loadDraft(draft_id)).resolves.toEqual(saved);
  expect(fetch.mock.calls).toEqual([
    [`${base}/drafts`, expect.objectContaining({ method: 'POST', body: JSON.stringify({ request_id }) })],
    [`${base}/requests/${request_id}`, expect.objectContaining({ method: 'GET' })],
    [`${base}/drafts/${draft_id}`, expect.objectContaining({ method: 'GET' })],
  ]);
});

test.each([{ action: 'fund' }, { request_id: 'other' }, { applied: false }, { draft_id: '../other' }])(
  'rejects an unrelated or invalid start receipt: %j', async (invalid) => {
    jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ request_id, action: 'start', applied: true, draft_id, ...invalid }));
    await expect(draftReceipt(request_id)).rejects.toThrow(TypeError);
  },
);

test('sends the selected bytes, not the surrounding buffer, with the exact file extension and token', async () => {
  const upload = { payment_code, source: 'upload', bill };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(upload));
  const bytes = new Uint8Array([42, 0, 255, 128, 1]).subarray(1, 4);
  await expect(uploadBoleto('csrf', draft_id, '.pdf', bytes)).resolves.toEqual(upload);
  expect(fetch).toHaveBeenCalledWith(`${base}/drafts/${draft_id}/upload`, expect.objectContaining({
    method: 'POST', credentials: 'include', headers: {
      'Content-Type': 'application/octet-stream', 'X-File-Extension': '.pdf', 'X-CSRF-Token': 'csrf',
    },
  }));
  expect(new Uint8Array(fetch.mock.calls[0][1]?.body as ArrayBuffer)).toEqual(new Uint8Array([0, 255, 128]));
});

test('checks canonical typed identity and fills the demo principal from the encoded amount', async () => {
  const demo = { ...supplier, expense_details: 'Coffee', settlement_date: '2026-12-24' };
  const lookup = { payment_code, source: 'typed', bill: null, encoded_amount_centavos: '1999' };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(lookup)).mockResolvedValueOnce(json({ ...lookup, demo }));
  await expect(lookupBoleto('csrf', draft_id, { payment_code: `00190. ${payment_code.slice(5)}` })).resolves.toEqual(lookup);
  await expect(lookupBoleto('csrf', draft_id, { demo: '1', timing: 'now' })).resolves.toEqual({
    ...lookup, demo: { ...demo, amount_centavos: '1999' },
  });
});

test.each([
  { payment_code: variable }, { source: 'upload' }, { bill: { ...bill, amount_centavos: '2000' } },
  { bill: null, encoded_amount_centavos: 1999 }, { bill: { ...bill, due_date: '2026-02-30' } },
])('rejects malformed or conflicting lookup details: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ payment_code, source: 'typed', bill, ...invalid }));
  await expect(lookupBoleto('csrf', draft_id, { payment_code })).rejects.toThrow(TypeError);
});

test('posts only exact draft fields and distinguishes discard from saved cancellation', async () => {
  const fields = { ...supplier, payment_code: variable, amount_centavos: '9007199254740993', expense_details: '' };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ draft_id, payment_id, status: 'DRAFT' }))
    .mockResolvedValueOnce(json({ draft_id, status: 'CANCELED' }))
    .mockResolvedValueOnce(json({ draft_id: 'new', status: 'CANCELED' }));
  const input = { ...fields, registry_key: 'private' };
  await expect(saveDraft('csrf', draft_id, input)).resolves.toBe(payment_id);
  await cancelDraft('csrf', draft_id, true);
  await cancelDraft('csrf', 'new', false);
  expect(fetch.mock.calls.map(([url, init]) => [url, JSON.parse(String(init?.body))])).toEqual([
    [`${base}/drafts/${draft_id}/save`, fields], [`${base}/drafts/${draft_id}/cancel`, {}],
    [`${base}/drafts/new/discard`, {}],
  ]);
});

test('rejects draft acknowledgements belonging to a different draft', async () => {
  const wrong = { ...saved, draft_id: 'other', status: 'DRAFT' };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(wrong)).mockResolvedValueOnce(json(wrong));
  await expect(loadDraft(draft_id)).rejects.toThrow(TypeError);
  await expect(saveDraft('csrf', draft_id, { ...bill, payment_code, expense_details: '' })).rejects.toThrow(TypeError);
});

test.each([
  { quote_centavos: '2042' }, { quote_centavos: 2043 }, { principal_centavos: '2000', quote_centavos: '2044' },
  { requested_date: '2026-12-24' }, { cutoff_rolled: false }, { is_scheduled: false }, { interest_days: -1 },
])('rejects an inconsistent total or settlement: %j', async (invalid) => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...quote, ...invalid }));
  await expect(quoteDraft('csrf', draft_id, payment_code, timing)).rejects.toThrow(TypeError);
});

test.each([
  { payment_id: 'other' }, { quote_id: 'other' }, { amount_centavos: '2044' }, { payee_name: 'Other' },
  { fine_centavos: '41', interest_centavos: '3' }, { due_date: '2026-12-25' }, { is_scheduled: false },
  { settlement_date: '2026-12-29' }, { approver_email: null }, { mock_code: '1234' }, { challenge_id: '' },
  { expires_at_sp: '2026-12-24T09:00:00' }, { schedule_enabled: 1 }, { approval_rule: 'unknown' },
])('refuses a mismatched or malformed challenge without sending confirmation: %j', async (invalid) => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...issued, ...invalid }));
  await expect(issueCode('csrf', quote)).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(1);
});

test('uses the reviewed quote and entered code once, then reads committed status after disconnect', async () => {
  const result = { payment_id, status: 'PENDING_APPROVAL', schedule_paused: false, rejection_code: null };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(quote)).mockResolvedValueOnce(json(issued))
    .mockRejectedValueOnce(new TypeError('offline')).mockResolvedValueOnce(json({ ...result, idempotency_key: 'private' }));
  await expect(quoteDraft('csrf', draft_id, payment_code, timing)).resolves.toEqual(quote);
  await expect(issueCode('csrf', quote)).resolves.toEqual(challenge);
  await expect(confirmPayment('csrf', challenge, '12345')).rejects.toThrow('offline');
  await expect(paymentStatusById(payment_id)).resolves.toEqual(result);
  expect(fetch.mock.calls).toEqual([
    [`${base}/drafts/${draft_id}/quote`, expect.objectContaining({ body: JSON.stringify({ canonical_payment_code: payment_code, ...timing }) })],
    [`${base}/payments/${payment_id}/code`, expect.objectContaining({ body: JSON.stringify({ action: 'submit', quote_id: quote.quote_id }) })],
    [`${base}/payments/${payment_id}/confirm`, expect.objectContaining({
      body: JSON.stringify({ action: 'submit', challenge_id: challenge.challenge_id, code: '12345' }),
    })],
    [`${base}/payments/${payment_id}/approval`, expect.objectContaining({ method: 'GET' })],
  ]);
});

test.each(['SCHEDULED', 'RETRY_SCHEDULED'])('preserves a paused %s outcome on confirmation and recovery', async (status) => {
  const result = { payment_id, status, schedule_paused: true };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(result)).mockResolvedValueOnce(json(result));
  await expect(confirmPayment('csrf', challenge, '01234')).resolves.toEqual(result);
  await expect(paymentStatusById(payment_id)).resolves.toEqual(result);
});

test.each([undefined, null, 1, 'false'])('rejects an invalid outcome schedule_paused: %j', async (schedule_paused) => {
  const result = { payment_id, status: 'SCHEDULED', schedule_paused };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(result)).mockResolvedValueOnce(json(result));
  await expect(confirmPayment('csrf', challenge, '01234')).rejects.toThrow(TypeError);
  await expect(paymentStatusById(payment_id)).rejects.toThrow(TypeError);
});

test('rejects unrelated or invalid payment outcomes', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(json({ payment_id: 'other', status: 'DRAFT', schedule_paused: false }))
    .mockResolvedValueOnce(json({ payment_id, status: 'PROCESSING', schedule_paused: false }))
    .mockResolvedValueOnce(json({ payment_id, status: 'UNKNOWN', schedule_paused: false }))
    .mockResolvedValueOnce(json({ payment_id: 'other', status: 'PAID', schedule_paused: false }));
  await expect(invalidateCode('csrf', challenge)).rejects.toThrow(TypeError);
  await expect(cancelPayment('csrf', payment_id)).rejects.toThrow(TypeError);
  await expect(reconcilePayment('csrf', payment_id)).rejects.toThrow(TypeError);
  await expect(confirmPayment('csrf', challenge, '01234')).rejects.toThrow(TypeError);
  expect(fetch).toHaveBeenCalledTimes(4);
});

test('preserves safe domain errors and access status even when error responses are malformed', async () => {
  const message = 'That code is incorrect.';
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ error: 'INVALID_OTP', message }, 409))
    .mockResolvedValueOnce(json({ error: 'INVALID_OTP', message: '<html>private</html>' }, 403))
    .mockResolvedValueOnce(new Response('{', { status: 401, headers: { 'Content-Type': 'application/json' } }));
  await expect(confirmPayment('csrf', challenge, '12345')).rejects.toMatchObject({ status: 409, code: 'INVALID_OTP', message });
  for (const status of [403, 401]) {
    await expect(paymentStatusById(payment_id)).rejects.toMatchObject({ status, message: `Demo request failed (${status}).` });
  }
  expect(fetch).toHaveBeenCalledTimes(3);
});
