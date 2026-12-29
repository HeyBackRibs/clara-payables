import {
  getIngestReceipt, getWeekly, ingestBills, origin, reviewWeekly, weeklyReceipt, type WeeklyRequest,
} from '../src/api';

const base = `${origin}/api/demo/v1`;
const request_id = 'df19b7ce-4f9f-4a26-94ae-31babf2e75ab';
const week_start = '2026-12-21';
const requested_date = '2026-12-24';
const bill = {
  bill_id: 'bill-a', payee_name: 'Supplier', payee_document: '00000000000004', due_date: week_start,
  amount_centavos: '9007199254740992', reason: null,
};
const excluded = { ...bill, bill_id: 'bill-b', payee_document: null, reason: 'Already paid at another bank.' };
const quote = {
  bill_id: bill.bill_id, quote_centavos: '9007199254740993', fine_centavos: '1', interest_centavos: '0',
  rejection_code: null, message: null,
};
const review = {
  batch_id: 'batch-1', stale: false, is_scheduled: true, requested_date, effective_settlement_date: requested_date,
  total_centavos: quote.quote_centavos, retry_of_batch_id: null, quotes: [quote],
};
const page = {
  viewer_user_id: 'operator-1', viewer_email: 'requester@example.com', viewer_role: 'operator', workspace_id: 'a'.repeat(32),
  today: '2026-12-23', week_start, week_end: '2026-12-27', previous_week: '2026-12-14', next_week: '2026-12-28',
  requested_date, execution_enabled: true, schedule_enabled: true, eligible: [bill], excluded: [excluded],
  selected: [bill.bill_id], review,
};
const body: WeeklyRequest = { request_id, week_start, requested_date, bill_id: [bill.bill_id, 'bill-c'] };
const receipt = { request_id, week_start, batch_id: review.batch_id, action: 'review', applied: true };
const ingest = { request_id, action: 'ingest', applied: true };
const signal = new AbortController().signal;

function json(value: unknown) {
  return new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
}

function post(path: string, data: object) {
  return [`${base}/${path}`, expect.objectContaining({
    method: 'POST', credentials: 'include', headers: { 'X-CSRF-Token': 'csrf', 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  })];
}

afterEach(() => { jest.restoreAllMocks(); });

test('reads the containing week and strips private fields from bills and exact quotes', async () => {
  const empty = { ...page, selected: [], review: null, requested_date: page.today };
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(empty)).mockResolvedValueOnce(json({
    ...page, registry_key: 'private', eligible: [{ ...bill, canonical_payment_code: 'private' }],
    review: { ...review, quotes: [{ ...quote, quote_id: 'private' }] },
  }));
  await expect(getWeekly(undefined, signal)).resolves.toEqual(empty);
  await expect(getWeekly(page.today, signal)).resolves.toEqual(page);
  const get = expect.objectContaining({ method: 'GET', credentials: 'include' });
  expect(fetch.mock.calls).toEqual([[`${base}/weekly`, get], [`${base}/weekly?week_start=${page.today}`, get]]);
});

test('keeps priced siblings, excluded refusals, stale prices and future previews distinct', async () => {
  const refused = {
    bill_id: excluded.bill_id, quote_centavos: null, fine_centavos: null, interest_centavos: null,
    rejection_code: 'ALREADY_PAID_ELSEWHERE', message: excluded.reason,
  };
  const incomplete = { ...review, total_centavos: null, quotes: [quote, refused] };
  const stale = { ...review, total_centavos: null, stale: true, retry_of_batch_id: 'previous', retry_eligible_ids: [] };
  const preview = { ...review, is_scheduled: false };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...page, review: incomplete }))
    .mockResolvedValueOnce(json({ ...page, eligible: [{ ...bill, amount_centavos: '9' }], review: stale }))
    .mockResolvedValueOnce(json({ ...page, schedule_enabled: false, review: preview }));
  for (const expected of [incomplete, stale, preview]) expect((await getWeekly(undefined, signal)).review).toEqual(expected);
});

test('keeps retryable failures outside a narrowed selection separate from unrelated eligible bills', async () => {
  const sibling = { ...bill, bill_id: 'bill-c' };
  const retry = { ...review, retry_of_batch_id: 'previous', retry_eligible_ids: [bill.bill_id, sibling.bill_id] };
  const narrowed = { ...page, eligible: [bill, sibling, { ...bill, bill_id: 'bill-d' }], review: retry };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(narrowed));
  await expect(getWeekly(undefined, signal)).resolves.toEqual(narrowed);
});

test.each([
  {}, { retry_eligible_ids: null }, { retry_eligible_ids: [] },
  { retry_eligible_ids: [bill.bill_id, bill.bill_id] }, { retry_eligible_ids: [bill.bill_id, excluded.bill_id] },
  { retry_eligible_ids: [bill.bill_id, 'missing'] },
])('rejects invalid eligibility on a current retry: %j', async change => {
  const retry = { ...review, retry_of_batch_id: 'previous', ...change };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...page, review: retry }));
  await expect(getWeekly(undefined, signal)).rejects.toThrow(TypeError);
});

test('preserves individual quotes when their exact total exceeds the signed bigint limit', async () => {
  const large = { ...bill, bill_id: 'large', amount_centavos: '9223372036854775806' };
  const prices = [quote, { ...quote, bill_id: large.bill_id, quote_centavos: '9223372036854775807' }];
  const overflow = { ...review, quotes: prices, total_centavos: null };
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({
    ...page, eligible: [bill, large], selected: [bill.bill_id, large.bill_id], review: overflow,
  }));
  await expect(getWeekly(undefined, signal)).resolves.toMatchObject({ review: overflow });
});

test.each([
  { viewer_role: 'admin' }, { viewer_user_id: '' }, { viewer_email: null }, { workspace_id: 'unknown' },
  { week_start: '2026-12-22' }, { week_end: '2026-12-28' }, { today: '2026-02-30' }, { schedule_enabled: 0 },
  { eligible: [bill, bill] }, { excluded: [bill] }, { selected: [excluded.bill_id] }, { selected: [] },
  { eligible: [{ ...bill, amount_centavos: 9007199254740992 }] }, { eligible: [{ ...bill, due_date: page.next_week }] },
  { review: { ...review, total_centavos: '9007199254740992' } }, { review: { ...review, stale: true } },
  { review: { ...review, retry_eligible_ids: [bill.bill_id] } },
  { review: { ...review, quotes: [quote, quote] } }, { review: { ...review, quotes: [{ ...quote, fine_centavos: '0' }] } },
  { review: { ...review, quotes: [{ ...quote, rejection_code: 'REGISTRY_TIMEOUT' }] } },
  { review: { ...review, effective_settlement_date: page.today } }, { review: { ...review, batch_id: '../other' } },
])('rejects inconsistent weekly data: %j', async change => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...page, ...change }));
  await expect(getWeekly(undefined, signal)).rejects.toThrow(TypeError);
});

test('sends only the selection and stale guards, and recovers a lost review by GET without resubmission', async () => {
  const replacement = { ...body, prior_batch_id: 'prior', new_run: 'yes' } as const;
  const input = { ...replacement, total_centavos: '1', viewer_role: 'operator' };
  const fetch = jest.spyOn(globalThis, 'fetch').mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce(json({ ...receipt, internal: 'private' }));
  await expect(reviewWeekly('csrf', input)).rejects.toThrow('offline');
  await expect(weeklyReceipt(request_id)).resolves.toEqual(receipt);
  expect(fetch.mock.calls).toEqual([
    post('weekly/review', replacement), [`${base}/requests/${request_id}`, expect.objectContaining({ method: 'GET' })],
  ]);
});

test('requires the posted week on success and the exact review identity on lookup', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(receipt))
    .mockResolvedValueOnce(json({ ...receipt, week_start: page.next_week }))
    .mockResolvedValueOnce(json({ ...receipt, action: 'ingest' }))
    .mockResolvedValueOnce(json({ ...receipt, request_id: 'other' }))
    .mockResolvedValueOnce(json({ ...receipt, batch_id: '../other' }));
  await expect(reviewWeekly('csrf', body)).resolves.toEqual(receipt);
  expect(fetch.mock.calls[0]).toEqual(post('weekly/review', body));
  await expect(reviewWeekly('csrf', body)).rejects.toThrow(TypeError);
  for (let i = 0; i < 3; i++) await expect(weeklyReceipt(request_id)).rejects.toThrow(TypeError);
});

test('accepts an applied ingest, its replay and a matching read-only receipt', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...ingest, draft_count: 5 }))
    .mockResolvedValueOnce(json({ ...ingest, already_applied: true })).mockResolvedValueOnce(json(ingest));
  await ingestBills('csrf', request_id);
  await ingestBills('csrf', request_id);
  await getIngestReceipt(request_id);
  expect(fetch.mock.calls).toEqual([post('demo/ingest', { request_id }), post('demo/ingest', { request_id }),
    [`${base}/requests/${request_id}`, expect.objectContaining({ method: 'GET' })]]);
});

test.each([
  { draft_count: 4 }, { draft_count: 11 }, { draft_count: '6' }, { already_applied: false },
  { already_applied: true, draft_count: 5 }, { action: 'fund', already_applied: true }, { draft_count: 5, applied: false },
])('rejects an invalid or ambiguous ingest acknowledgement: %j', async invalid => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...ingest, ...invalid }))
    .mockResolvedValueOnce(json({ ...ingest, action: 'fund' }));
  await expect(ingestBills('csrf', request_id)).rejects.toThrow(TypeError);
  await expect(getIngestReceipt(request_id)).rejects.toThrow(TypeError);
});

test('blocks malformed paths, repeated IDs and invalid dates before sending', async () => {
  const fetch = jest.spyOn(globalThis, 'fetch');
  await expect(getWeekly('2026-12-21&company=x', signal)).rejects.toThrow(TypeError);
  for (const bad of [{ week_start: page.today }, { bill_id: [] }, { bill_id: ['a', 'a'] }, { prior_batch_id: '../x' },
    { requested_date: '2026-02-29' }, { request_id: 'bad' }]) {
    await expect(reviewWeekly('csrf', { ...body, ...bad })).rejects.toThrow(TypeError);
  }
  await expect(weeklyReceipt('../other')).rejects.toThrow(TypeError);
  await expect(ingestBills('csrf', 'bad')).rejects.toThrow(TypeError);
  await expect(getIngestReceipt('bad')).rejects.toThrow(TypeError);
  expect(fetch).not.toHaveBeenCalled();
});
