import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { digestStringAsync, randomUUID } from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import { AppState, Platform } from 'react-native';

import * as api from '../src/api';
import { pendingKey } from '../src/pending';
import { Weekly } from '../src/Weekly';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-crypto', () => ({
  randomUUID: jest.fn(),
  CryptoDigestAlgorithm: { SHA256: 'SHA-256' },
  digestStringAsync: jest.fn(async (algorithm, value) =>
    jest.requireActual('crypto').createHash(algorithm).update(value).digest('hex')),
}));
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn(), deleteItemAsync: jest.fn() }));

const user = { user_id: 'demo-001', role: 'operator', email: 'operator@clara.test', company_name: 'Atlas Comércio' } as const;
const props = {
  user, token: 'signed-in', refreshing: false, recovery: null, onAccessDenied: jest.fn(), onReviewed: jest.fn(),
  onRefresh: jest.fn(), onLogout: jest.fn(), onOpen: jest.fn(), onWeek: jest.fn(),
};
const signedIn = { csrf_token: props.token, user };
const id = 'c969859a-110f-4c5d-9ce0-831c87cf1185';
const today = '2026-12-28';
const bill = { bill_id: 'a', payee_name: 'Atlas', payee_document: '12345678000195', due_date: today, amount_centavos: '10000', reason: null };
const data: api.WeeklyData = {
  workspace_id: 'a'.repeat(32), viewer_user_id: user.user_id, viewer_email: user.email, viewer_role: user.role,
  week_start: today, week_end: '2027-01-03', today, previous_week: '2026-12-21', next_week: '2027-01-04',
  requested_date: today, execution_enabled: true, schedule_enabled: true,
  eligible: [bill, { ...bill, bill_id: 'b', payee_name: 'Solar' }],
  excluded: [{ ...bill, bill_id: 'c', payee_name: null, payee_document: null, reason: 'Already paid elsewhere' }],
  selected: [], review: null,
};
const review: NonNullable<api.WeeklyData['review']> = {
  batch_id: 'batch-a', stale: false, requested_date: today, effective_settlement_date: '2026-12-29', is_scheduled: false,
  total_centavos: '10210', retry_of_batch_id: null, quotes: [{
    bill_id: 'a', quote_centavos: '10210', fine_centavos: '200', interest_centavos: '10', rejection_code: null, message: null,
  }],
};
const reviewed = { ...data, selected: ['a'], review };
const receipt: api.WeeklyReceipt = { action: 'review', applied: true, request_id: id, batch_id: review.batch_id, week_start: today };
const key = pendingKey('review', data.workspace_id, user.user_id);
const originalState = AppState.currentState;
const saved = new Map<string, string>();

beforeEach(() => {
  AppState.currentState = 'active';
  jest.clearAllMocks();
  saved.clear();
  jest.mocked(randomUUID).mockReturnValue(id);
  jest.mocked(SecureStore.getItemAsync).mockImplementation(async name => saved.get(name) ?? null);
  jest.mocked(SecureStore.setItemAsync).mockImplementation(async (name, value) => { saved.set(name, value); });
  jest.mocked(SecureStore.deleteItemAsync).mockImplementation(async name => { saved.delete(name); });
});

afterEach(() => {
  AppState.currentState = originalState;
  jest.restoreAllMocks();
});

async function press(name: string) {
  await fireEvent.press(await screen.findByRole('button', { name }));
}

async function check(name: string) {
  await fireEvent.press(await screen.findByRole('checkbox', { name }));
}

async function pick(label: string, timestamp: string) {
  await press(label);
  await fireEvent(screen.getByLabelText(`${label} picker`), 'valueChange', {}, new Date(timestamp));
  if (Platform.OS === 'ios') await press('Set date');
}

test('week navigation uses server boundaries and the São Paulo day; excludes are never selectable', async () => {
  await render(<Weekly {...props} data={data} />);
  await press('Previous week');
  await press('Next week');
  expect(screen.getByText('Already paid elsewhere')).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: /Payee not listed/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Review' })).toBeDisabled();
  await pick('Week containing', '2027-01-20T01:30:00Z');
  expect(screen.queryByText('Review')).toBeNull();
  await press('View week');
  expect(props.onWeek.mock.calls).toEqual([['2026-12-21'], ['2027-01-04'], ['2027-01-19']]);
});

test('only an ID and opaque fingerprint persist before posting; a lost response recovers without opening submission', async () => {
  let stored: [string, string][] = [];
  const post = jest.spyOn(api, 'reviewWeekly').mockImplementation(async () => {
    stored = [...saved];
    throw new Error('lost response');
  });
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockResolvedValue(receipt);
  await render(<Weekly {...props} data={data} />);
  await check('Select all eligible boletos');
  expect(screen.getByText('2 selected')).toBeVisible();
  await check('Atlas · a');
  await pick('Payment date', '2026-12-27T12:00:00Z');
  expect(screen.getByRole('button', { name: 'Review' })).toBeDisabled();
  await pick('Payment date', '2026-12-31T01:30:00Z');
  await press('Review');
  await waitFor(() => expect(props.onReviewed).toHaveBeenCalledWith(receipt, true));
  expect(post.mock.calls).toEqual([[props.token, { request_id: id, week_start: today, requested_date: '2026-12-30', bill_id: ['b'] }]]);
  expect(stored).toEqual([[key, expect.stringMatching(new RegExp(`^${id}:[a-f0-9]{64}$`))]]);
  expect(lookup).toHaveBeenCalledWith(id);
  expect(saved.get(key)).toBe(stored[0][1]);
  expect(props.onOpen).not.toHaveBeenCalled();
});

test('a complete review opens deliberately; editing removes old prices and submission even after undo', async () => {
  await render(<Weekly {...props} data={reviewed} />);
  expect(await screen.findByText('Total R$ 102,10')).toBeVisible();
  expect(screen.getByText('Effective settlement: 29/12/2026')).toBeVisible();
  expect(screen.getByText('Reviewed amount R$ 102,10')).toBeVisible();
  expect(screen.getByText('Fine R$ 2,00')).toBeVisible();
  expect(screen.getByText('Interest R$ 0,10')).toBeVisible();
  expect(props.onOpen).not.toHaveBeenCalled();
  await press('View batch');
  expect(props.onOpen).toHaveBeenCalledWith({ kind: 'batch', id: review.batch_id });
  await check('Solar · b');
  await check('Solar · b');
  expect(screen.queryByText('View batch')).toBeNull();
  expect(screen.queryByText(/R\$ 102,10/)).toBeNull();
  expect(screen.getByText(/Review out of date/)).toBeVisible();
});

test('incomplete quotes preserve sibling prices and explain the refused item, without a total or submit action', async () => {
  const quotes = [...review.quotes, { bill_id: 'b', quote_centavos: null, fine_centavos: null, interest_centavos: null,
    rejection_code: 'REGISTRY_UNAVAILABLE', message: 'Registry unavailable' }];
  await render(<Weekly {...props} data={{ ...data, selected: ['a', 'b'], review: { ...review, total_centavos: null, quotes } }} />);
  expect(await screen.findByText('Review incomplete')).toBeVisible();
  expect(screen.getByText('Reviewed amount R$ 102,10')).toBeVisible();
  expect(screen.getByText(/Registry unavailable/)).toBeVisible();
  expect(screen.queryByText(/^Total /)).toBeNull();
  expect(screen.queryByText('View batch')).toBeNull();
});

test.each([
  { kind: 'stale', weekly: { ...reviewed, review: { ...review, stale: true, total_centavos: null } }, warning: /Review out of date/ },
  { kind: 'paused', weekly: { ...reviewed, execution_enabled: false }, warning: /submission is paused/ },
  { kind: 'preview', weekly: { ...reviewed, requested_date: '2026-12-29', review: { ...review, requested_date: '2026-12-29' } }, warning: /Preview only/ },
  { kind: 'scheduling off', weekly: { ...reviewed, requested_date: '2026-12-29', schedule_enabled: false,
    review: { ...review, requested_date: '2026-12-29', is_scheduled: true } }, warning: /Preview only/ },
])('$kind cannot open submission', async ({ kind, weekly, warning }) => {
  await render(<Weekly {...props} data={weekly} />);
  expect(await screen.findByText(warning)).toBeVisible();
  expect(screen.queryByText('View batch')).toBeNull();
  expect(!!screen.queryByText(/Reviewed amount/)).toBe(kind !== 'stale');
});

test('retry only offers failed items; a separate run explicitly opts into the wider selection', async () => {
  const post = jest.spyOn(api, 'reviewWeekly').mockResolvedValue(receipt);
  await render(<Weekly {...props} data={{ ...reviewed, review: { ...review, retry_of_batch_id: 'source', retry_eligible_ids: ['a'] } }} />);
  await check('Select all failed items');
  expect(screen.getByText('0 selected')).toBeVisible();
  await check('Select all failed items');
  expect(screen.getByText('1 selected')).toBeVisible();
  expect(screen.queryByRole('checkbox', { name: 'Solar · b' })).toBeNull();
  await check('Start a separate run');
  await check('Select all eligible boletos');
  await press('Review');
  expect(post).toHaveBeenCalledWith(props.token, { request_id: id, week_start: today, requested_date: today,
    bill_id: ['a', 'b'], prior_batch_id: review.batch_id, new_run: 'yes' });
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, false);
});

test('reopening a narrowed retry leaves the omitted failure unchecked but available for a fresh review', async () => {
  const post = jest.spyOn(api, 'reviewWeekly').mockResolvedValue(receipt);
  const retry = { ...review, retry_of_batch_id: 'source', retry_eligible_ids: ['a', 'b'] };
  await render(<Weekly {...props} data={{ ...reviewed, review: retry }} />);
  expect(await screen.findByRole('checkbox', { name: 'Solar · b' })).not.toBeChecked();
  await check('Solar · b');
  expect(screen.getByText('2 selected')).toBeVisible();
  expect(screen.queryByText('View batch')).toBeNull();
  await press('Review');
  expect(post).toHaveBeenCalledWith(props.token, { request_id: id, week_start: today, requested_date: today,
    bill_id: ['a', 'b'], prior_batch_id: review.batch_id });
});

test('a definitive stale review response clears the request and does not restore the superseded prices', async () => {
  jest.spyOn(api, 'reviewWeekly').mockRejectedValue(new api.ApiError(409, 'STALE_REVIEW', 'Reload the current review.'));
  await render(<Weekly {...props} data={reviewed} />);
  await press('Review');
  expect(await screen.findByText('Reload the current review.')).toBeVisible();
  expect(screen.queryByText('View batch')).toBeNull();
  expect(screen.queryByText(/Reviewed amount/)).toBeNull();
  expect(saved.has(key)).toBe(false);
});

test('a retry past cutoff keeps the original ID until its stale review is recovered and must be repriced', async () => {
  const post = jest.spyOn(api, 'reviewWeekly').mockRejectedValueOnce(new Error('lost response'))
    .mockRejectedValue(new api.ApiError(409, 'STALE_REVIEW'));
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<Weekly {...props} data={data} />);
  await check('Atlas · a');
  await press('Review');
  const original = saved.get(key);
  await press('Retry same request');
  expect(await screen.findByText(/Review status unknown/)).toBeVisible();
  expect(saved.get(key)).toBe(original);
  expect(props.onReviewed).not.toHaveBeenCalled();

  lookup.mockResolvedValue(receipt);
  await press('Retry same request');
  expect(post.mock.calls.map(([, request]) => request.request_id)).toEqual([id, id, id]);
  expect(lookup.mock.calls).toEqual([[id], [id], [id]]);
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, true);
  expect(saved.get(key)).toBe(original);

  await screen.unmount();
  await render(<Weekly {...props} data={{ ...reviewed, review: { ...review, stale: true } }} deliveredId={id} recovered />);
  expect(await screen.findByText(/Review out of date/)).toBeVisible();
  expect(saved.has(key)).toBe(false);
  expect(screen.queryByText('View batch')).toBeNull();
  expect(screen.queryByText(/Reviewed amount/)).toBeNull();
  expect(screen.getByRole('button', { name: 'Review' })).toBeEnabled();
});

test('an unrecorded stale retry can be released explicitly after a fresh missing-receipt check', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  const post = jest.spyOn(api, 'reviewWeekly').mockRejectedValueOnce(new Error('never arrived'))
    .mockRejectedValue(new api.ApiError(409, 'STALE_REVIEW'));
  const checkReceipt = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<Weekly {...props} data={reviewed} />);
  await press('Review');
  await press('Retry same request');
  await screen.findByText(/Review status unknown/);
  expect(saved.has(key)).toBe(true);
  await press('Check and forget if missing');
  expect(checkReceipt.mock.calls).toEqual([[id], [id], [id]]);
  expect(saved.has(key)).toBe(false);
  expect(props.onWeek).toHaveBeenCalledWith(today);
  await screen.unmount();
  await render(<Weekly {...props} data={{ ...reviewed, review: { ...review, batch_id: 'replacement' } }} />);
  expect(await screen.findByRole('button', { name: 'Review' })).toBeEnabled();
  expect(post).toHaveBeenCalledTimes(2);
});

test('a failed durable write blocks dispatch and requires a successful storage read', async () => {
  const post = jest.spyOn(api, 'reviewWeekly');
  jest.mocked(SecureStore.setItemAsync).mockRejectedValueOnce(new Error('storage offline'));
  await render(<Weekly {...props} data={reviewed} />);
  await press('Review');
  expect(await screen.findByText(/Could not access/)).toBeVisible();
  await press('Try again');
  expect(await screen.findByRole('button', { name: 'Review' })).toBeEnabled();
  expect(post).not.toHaveBeenCalled();
});

test('a returning screen waits for an interrupted request; a missing receipt permits only explicit same-ID retry', async () => {
  const first = Promise.withResolvers<api.WeeklyReceipt>();
  const post = jest.spyOn(api, 'reviewWeekly').mockReturnValueOnce(first.promise).mockResolvedValue(receipt);
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<Weekly {...props} data={data} />);
  await check('Atlas · a');
  await press('Review');
  expect(screen.queryByRole('button', { name: 'Review' })).toBeNull();
  await screen.unmount();
  await render(<Weekly {...props} data={data} />);
  expect(lookup).not.toHaveBeenCalled();
  await act(async () => { first.reject(new Error('offline')); });
  await press('Check status');
  expect(await screen.findByText(/Review status unknown/)).toBeVisible();
  expect(lookup.mock.calls).toEqual([[id], [id]]);
  expect(post).toHaveBeenCalledTimes(1);
  expect(saved.get(key)).toMatch(new RegExp(`^${id}:[a-f0-9]{64}$`));
  await check('Atlas · a');
  await press('Retry same request');
  expect(post).toHaveBeenCalledTimes(2);
  expect(post.mock.calls[1]).toEqual(post.mock.calls[0]);
  expect(randomUUID).toHaveBeenCalledTimes(1);
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, true);
});

test('edited bills or date cannot reuse an ambiguous ID; restoring the same set in a different order can', async () => {
  const post = jest.spyOn(api, 'reviewWeekly').mockRejectedValueOnce(new Error('offline')).mockResolvedValue(receipt);
  jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<Weekly {...props} data={data} />);
  await check('Select all eligible boletos');
  await press('Review');
  const original = saved.get(key);
  await check('Atlas · a');
  await press('Retry same request');
  expect(await screen.findByText(/Cannot verify/)).toBeVisible();
  await check('Atlas · a');
  await pick('Payment date', '2026-12-30T12:00:00Z');
  await press('Retry same request');
  expect(await screen.findByText(/Cannot verify/)).toBeVisible();
  expect(post).toHaveBeenCalledTimes(1);
  expect(saved.get(key)).toBe(original);
  expect(props.onReviewed).not.toHaveBeenCalled();
  await pick('Payment date', '2026-12-28T12:00:00Z');
  await press('Retry same request');
  expect(post.mock.calls[1]).toEqual(post.mock.calls[0]);
  expect(randomUUID).toHaveBeenCalledTimes(1);
});

test('a remount looks up first and cannot replay a changed week, replacement guard or separate-run flag', async () => {
  const post = jest.spyOn(api, 'reviewWeekly').mockRejectedValue(new Error('offline'));
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  const failed = { ...reviewed, review: { ...review, retry_of_batch_id: 'source', retry_eligible_ids: ['a'] } };
  await render(<Weekly {...props} data={failed} />);
  await press('Review');
  const original = saved.get(key);
  for (const changed of [
    { ...failed, week_start: '2027-01-04', week_end: '2027-01-10' },
    { ...failed, review: { ...failed.review, batch_id: 'replacement' } },
    failed,
  ]) {
    await screen.unmount();
    await render(<Weekly {...props} data={changed} />);
    expect(await screen.findByText(/Review status unknown/)).toBeVisible();
    if (changed === failed) {
      await check('Start a separate run');
      await check('Atlas · a');
    }
    await press('Retry same request');
    expect(await screen.findByText(/Cannot verify/)).toBeVisible();
    expect(saved.get(key)).toBe(original);
  }
  expect(lookup.mock.calls).toEqual([[id], [id], [id], [id]]);
  expect(post).toHaveBeenCalledTimes(1);
  expect(randomUUID).toHaveBeenCalledTimes(1);
  lookup.mockResolvedValue(receipt);
  await press('Check status');
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, true);
});

test('a payload conflict recovers the original review, never reports the edited selection as accepted', async () => {
  jest.spyOn(api, 'reviewWeekly').mockRejectedValue(new api.ApiError(409, 'IDEMPOTENCY_PAYLOAD_CONFLICT'));
  jest.spyOn(api, 'weeklyReceipt').mockResolvedValue(receipt);
  await render(<Weekly {...props} data={data} />);
  await check('Solar · b');
  await press('Review');
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, true);
  await screen.unmount();
  await render(<Weekly {...props} data={reviewed} deliveredId={id} recovered />);
  expect(await screen.findByText(/Recovered the original review. Later edits were not applied/)).toBeVisible();
  expect(await screen.findByRole('checkbox', { name: 'Atlas · a' })).toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Solar · b' })).not.toBeChecked();
});

test('a request discovered on Review must be checked first; a late receipt prevents forgetting it', async () => {
  const post = jest.spyOn(api, 'reviewWeekly');
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValueOnce(new api.ApiError(404)).mockResolvedValue(receipt);
  await render(<Weekly {...props} data={reviewed} />);
  await screen.findByRole('button', { name: 'Review' });
  saved.set(key, id);
  await press('Review');
  expect(lookup).toHaveBeenCalledWith(id);
  await check('Solar · b');
  await press('Check and forget if missing');
  expect(props.onReviewed).toHaveBeenCalledWith(receipt, true);
  expect(props.onWeek).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
  expect(randomUUID).not.toHaveBeenCalled();
});

test('a legacy ID is lookup-only; forgetting requires a fresh 404 and reloads without posting', async () => {
  const verify = jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  saved.set(key, id);
  const post = jest.spyOn(api, 'reviewWeekly');
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<Weekly {...props} data={reviewed} />);
  await press('Retry same request');
  expect(await screen.findByText(/Cannot verify/)).toBeVisible();
  lookup.mockRejectedValueOnce(new Error('offline'));
  await press('Check and forget if missing');
  expect(saved.get(key)).toBe(id);
  expect(props.onWeek).not.toHaveBeenCalled();
  expect(verify).not.toHaveBeenCalled();
  await press('Check and forget if missing');
  expect(verify).toHaveBeenCalledTimes(1);
  expect(lookup.mock.calls).toEqual([[id], [id], [id]]);
  expect(saved.has(key)).toBe(false);
  expect(props.onWeek).toHaveBeenCalledWith(today);
  expect(post).not.toHaveBeenCalled();
  expect(randomUUID).not.toHaveBeenCalled();
});

test.each([
  { reason: 'operator changed', session: { ...signedIn, user: { ...user, user_id: 'other' } } },
  { reason: 'email changed', session: { ...signedIn, user: { ...user, email: 'other@clara.test' } } },
  { reason: 'role changed', session: { ...signedIn, user: { ...user, role: 'approver' as const } } },
  { reason: 'token rotated', session: { ...signedIn, csrf_token: 'rotated' } },
  { reason: 'verification failed', session: null },
])('forgetting a missing review preserves the original request when $reason', async ({ session }) => {
  const original = `${id}:${'f'.repeat(64)}`;
  saved.set(key, original);
  const post = jest.spyOn(api, 'reviewWeekly');
  const lookup = jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(404));
  const verify = jest.spyOn(api, 'getSession');
  if (session) verify.mockResolvedValue(session);
  else verify.mockRejectedValue(new Error('offline'));

  await render(<Weekly {...props} data={reviewed} />);
  await press('Check and forget if missing');
  expect(lookup.mock.calls).toEqual([[id], [id]]);
  expect(verify).toHaveBeenCalledTimes(1);
  expect(props.onAccessDenied).toHaveBeenCalledTimes(1);
  expect(SecureStore.deleteItemAsync).not.toHaveBeenCalled();
  expect(saved.get(key)).toBe(original);
  expect(post).not.toHaveBeenCalled();
  expect(props.onWeek).not.toHaveBeenCalled();
  expect(props.onRefresh).not.toHaveBeenCalled();
  expect(props.onReviewed).not.toHaveBeenCalled();
});

test('backgrounding during fingerprinting prevents both persistence and dispatch', async () => {
  const post = jest.spyOn(api, 'reviewWeekly');
  jest.mocked(digestStringAsync).mockImplementationOnce(async () => {
    AppState.currentState = 'background';
    return 'f'.repeat(64);
  });
  await render(<Weekly {...props} data={reviewed} />);
  await press('Review');
  expect(SecureStore.setItemAsync).not.toHaveBeenCalled();
  expect(post).not.toHaveBeenCalled();
});

test('backgrounding during persistence suppresses the write; a later access denial retains the ID', async () => {
  const post = jest.spyOn(api, 'reviewWeekly');
  jest.spyOn(api, 'weeklyReceipt').mockRejectedValue(new api.ApiError(403));
  jest.mocked(SecureStore.setItemAsync).mockImplementationOnce(async (name, value) => {
    saved.set(name, value);
    AppState.currentState = 'background';
  });
  await render(<Weekly {...props} data={reviewed} />);
  await press('Review');
  expect(post).not.toHaveBeenCalled();
  await screen.unmount();
  AppState.currentState = 'active';
  await render(<Weekly {...props} data={reviewed} />);
  await waitFor(() => expect(props.onAccessDenied).toHaveBeenCalledTimes(1));
  expect(saved.get(key)).toMatch(new RegExp(`^${id}:[a-f0-9]{64}$`));
  expect(post).not.toHaveBeenCalled();
});

test('a mismatched viewer cannot access recovery or storage; a matching viewer can reopen the original submission', async () => {
  const recovery = { kind: 'batch', id: 'original' } as const;
  await render(<Weekly {...props} data={{ ...data, viewer_user_id: 'other' }} recovery={recovery} />);
  expect(screen.queryByText('Recover submission')).toBeNull();
  expect(SecureStore.getItemAsync).not.toHaveBeenCalled();
  await screen.rerender(<Weekly {...props} data={reviewed} recovery={recovery} />);
  await press('Recover submission');
  expect(props.onOpen).toHaveBeenCalledWith(recovery);
  expect(screen.queryByText('View batch')).toBeNull();
});
