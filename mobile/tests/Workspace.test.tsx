import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { randomUUID } from 'expo-crypto';
import { getDocumentAsync, type DocumentPickerResult } from 'expo-document-picker';
import * as SecureStore from 'expo-secure-store';
import { useLayoutEffect } from 'react';
import { AppState } from 'react-native';

import Workspace from '../app/index';
import * as api from '../src/api';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-crypto', () => ({ randomUUID: jest.fn() }));
jest.mock('expo-document-picker', () => ({ getDocumentAsync: jest.fn() }));
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn(), deleteItemAsync: jest.fn() }));

const preset = { email: 'operator@clara.test', password: 'local' };
const guest = { csrf_token: 'guest', user: null, presets: { operator: preset, approver: preset, admin: preset } };
const signedIn = {
  csrf_token: 'signed-in',
  user: { user_id: 'demo-001', company_name: 'Atlas Comércio', email: preset.email, role: 'operator' },
} as const;
const overview = {
  account: { posted_balance_centavos: '20000', available_balance_centavos: '20000', active_holds_centavos: '0' },
  payments: { counts: { overview: 0, pending: 0, drafts: 0 }, pending_centavos: '0', sent_centavos: '0', payments: [] },
};

const accountData = { ...overview.account, workspace_id: 'a'.repeat(32), entries: [] };
const searchData = { workspace_id: accountData.workspace_id, schedule_enabled: true, counts: overview.payments.counts, payments: [] };
const draft = {
  payment_id: 'a', payee_name: 'Previous recipient', amount_centavos: '1357', status: 'DRAFT', due_date: '2026-12-28',
};
const payments = { ...overview.payments, counts: { overview: 1, drafts: 1, pending: 0 }, payments: [draft] };
const requestId = 'c969859a-110f-4c5d-9ce0-831c87cf1185';
const openingEntry: api.LedgerEntry = {
  entry_id: 'a', entry_type: 'FUNDING', payment_id: null, amount_centavos: '20000', created_at_sp: '2026-12-23T10:00:00-03:00',
};
const fundedAccount = {
  ...accountData, posted_balance_centavos: '50000', available_balance_centavos: '50000',
  entries: [
    { ...openingEntry, entry_id: 'b', amount_centavos: '30000', created_at_sp: '2026-12-24T10:00:00-03:00' },
    openingEntry,
  ],
};

function mockPendingStore() {
  const saved = new Map<string, string>();
  jest.mocked(randomUUID).mockReturnValue(requestId);
  jest.mocked(SecureStore.getItemAsync).mockImplementation(async key => saved.get(key) ?? null);
  jest.mocked(SecureStore.setItemAsync).mockImplementation(async (key, value) => { saved.set(key, value); });
  jest.mocked(SecureStore.deleteItemAsync).mockImplementation(async key => { saved.delete(key); });
  return saved;
}

async function open(content = <Workspace />, gcTime = 0) {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime } } });
  await render(<QueryClientProvider client={cache}>{content}</QueryClientProvider>);
  return cache;
}

async function press(name: string) {
  const button = await screen.findByRole('button', { name });
  await fireEvent.press(button);
}

function watchAppState() {
  const events = jest.spyOn(AppState, 'addEventListener').mockClear();
  return async (state: 'background' | 'active') => {
    AppState.currentState = state;
    await act(async () => {
      for (const [type, notify] of events.mock.calls) if (type === 'change') notify(state);
    });
  };
}

const initialState = AppState.currentState;
beforeEach(() => { AppState.currentState = 'active'; });
afterEach(() => {
  AppState.currentState = initialState;
  jest.restoreAllMocks();
  jest.mocked(getDocumentAsync).mockReset();
  jest.mocked(SecureStore.getItemAsync).mockReset();
  jest.mocked(SecureStore.setItemAsync).mockReset();
  jest.mocked(SecureStore.deleteItemAsync).mockReset();
  jest.mocked(randomUUID).mockReset();
});

test('a failed sign-in stays on the form; sign-out hides balances even when the server is unreachable', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(guest).mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'signIn').mockRejectedValueOnce(new api.ApiError(401)).mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const signOut = jest.spyOn(api, 'signOut').mockRejectedValueOnce(new Error('offline')).mockResolvedValue(undefined);
  await open();
  await press('Operator');
  await press('Sign in');
  expect(await screen.findByRole('alert')).toHaveTextContent(/Check the role/);
  await press('Sign in');
  await press('Show amounts');
  expect(screen.getAllByText('R$ 200,00')).toHaveLength(2);
  await press('Sign out');
  expect(await screen.findByText(/Sign-out not confirmed/)).toBeVisible();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
  expect(screen.queryByText(/R\$/)).toBeNull();
  expect(signOut).toHaveBeenCalledTimes(1);
  await press('Try again');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(screen.getByLabelText('Password')).toHaveDisplayValue('');
});

test.each([
  { ...signedIn.user, role: 'admin' as const },
  { ...signedIn.user, email: 'another@clara.test' },
])('a different actor after an interrupted login stays behind sign-out', async user => {
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(guest).mockResolvedValueOnce({ ...signedIn, user }).mockResolvedValue(guest);
  const submit = jest.spyOn(api, 'signIn').mockRejectedValue(new TypeError('unexpected identity'));
  const load = jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'signOut').mockResolvedValue(undefined);
  await open();
  await press('Operator');
  await press('Sign in');
  expect(await screen.findByText(/does not match your selection/)).toBeVisible();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
  expect(load).not.toHaveBeenCalled();
  expect(submit).toHaveBeenCalledTimes(1);
  await press('Sign out');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
});

test('a lost login response that committed leaves no stale error after expiry', async () => {
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(guest).mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  const submit = jest.spyOn(api, 'signIn').mockRejectedValue(new TypeError('disconnected'));
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  await open();
  await press('Operator');
  await press('Sign in');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
  await changeState('active');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(submit).toHaveBeenCalledTimes(1);
});

test('a lost login response without a session reports failure and does not replay', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValue(guest);
  const submit = jest.spyOn(api, 'signIn').mockRejectedValue(new TypeError('disconnected'));
  await open();
  await press('Operator');
  await press('Sign in');
  expect(await screen.findByRole('alert')).toHaveTextContent(/Sign-in interrupted/);
  expect(submit).toHaveBeenCalledTimes(1);
});

test.each([
  { reason: 'offline', error: new Error('offline'), session: signedIn },
  { reason: '403', error: new api.ApiError(403), session: { ...signedIn, csrf_token: 'rotated' } },
])('retry after $reason reloads once with the revalidated same-user token', async ({ error, session }) => {
  const check = jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(session);
  const read = jest.spyOn(api, 'getDashboard').mockRejectedValueOnce(error).mockResolvedValue(overview);
  await open();
  await press('Try again');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
  expect(check).toHaveBeenCalledTimes(2);
  expect(read).toHaveBeenCalledTimes(2);
  expect(read.mock.calls[1][0]).toBe(session.csrf_token);
});

test.each(['Account refresh', 'funding POST', 'receipt lookup'])('%s access denial blocks the workspace until explicit revalidation', async source => {
  const changeState = watchAppState();
  const saved = mockPendingStore();
  const check = jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getAccount').mockResolvedValueOnce(accountData).mockRejectedValue(new api.ApiError(403));
  const fund = jest.spyOn(api, 'fundAccount').mockRejectedValue(
    source === 'funding POST' ? new api.ApiError(401) : new Error('lost response'),
  );
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockRejectedValue(new api.ApiError(403));
  await open();
  await screen.findByText('Atlas Comércio');
  await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
  await screen.findByText('Transaction history');
  await press('Show amounts');
  expect(screen.getAllByText('R$ 200,00')).toHaveLength(2);
  await press(source === 'Account refresh' ? 'Refresh' : 'Fund account');

  const denied = 'Your session changed. Check access again.';
  expect(await screen.findByText(denied)).toBeVisible();
  expect(screen.queryAllByRole('tab')).toHaveLength(0);
  expect(screen.queryAllByText(/R\$|Transaction history|Available balance|Atlas Comércio/)).toHaveLength(0);
  expect(screen.queryByRole('button', { name: /Fund account|Retry same request|Check status/ })).toBeNull();
  await changeState('background');
  await changeState('active');
  expect(screen.getByText(denied)).toBeVisible();
  expect(check).toHaveBeenCalledTimes(1);
  await press('Try again');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(check).toHaveBeenCalledTimes(2);
  expect(fund).toHaveBeenCalledTimes(source === 'Account refresh' ? 0 : 1);
  expect(receipt.mock.calls).toEqual(source === 'receipt lookup' ? [[requestId]] : []);
  expect([...saved.values()]).toEqual(source === 'Account refresh' ? [] : [requestId]);
});

test('a confirmed credit hides the previous Account and Done until the fresh ledger arrives', async () => {
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const { promise, resolve } = Promise.withResolvers<api.AccountData>();
  const read = jest.spyOn(api, 'getAccount').mockResolvedValueOnce({ ...accountData, entries: [openingEntry] })
    .mockReturnValue(promise);
  await open();
  await screen.findByText('Atlas Comércio');
  await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
  await press('Show amounts');
  expect(screen.getAllByText('R$ 200,00')).toHaveLength(3);
  expect(screen.getByText('23/12/2026 · 10:00:00')).toBeVisible();
  await press('Fund account');
  expect(await screen.findByText('Updating account…')).toBeVisible();
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.queryAllByText(/R\$|23\/12\/2026|^Account funded$/)).toHaveLength(0);
  expect(screen.queryAllByRole('button', { name: /Show amounts|Hide amounts|Done|Fund account/ })).toHaveLength(0);

  await act(async () => resolve(fundedAccount));
  expect(await screen.findByRole('button', { name: 'Done' })).toBeVisible();
  if (screen.queryByRole('button', { name: 'Show amounts' })) await press('Show amounts');
  expect(screen.getAllByText('R$ 500,00')).toHaveLength(2);
  expect(screen.getByText('R$ 300,00')).toBeVisible();
});

test('same-actor retry after funding denial returns to masked Home and recovers the saved receipt without replay', async () => {
  const saved = mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue({ ...signedIn, csrf_token: 'rotated' });
  const home = jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getAccount').mockResolvedValueOnce(accountData).mockResolvedValue(fundedAccount);
  const fund = jest.spyOn(api, 'fundAccount').mockRejectedValue(new api.ApiError(403));
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await open();
  await press('Show amounts');
  await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
  await press('Fund account');
  await screen.findByText('Your session changed. Check access again.');
  expect([...saved.values()]).toEqual([requestId]);
  expect(receipt).not.toHaveBeenCalled();
  await press('Try again');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
  expect(home.mock.calls.at(-1)?.[0]).toBe('rotated');
  expect(screen.getByRole('button', { name: 'Show amounts' })).toBeVisible();
  expect(screen.queryByText(/R\$/)).toBeNull();
  await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
  expect(await screen.findByRole('button', { name: 'Done' })).toBeVisible();
  expect(receipt.mock.calls).toEqual([[requestId]]);
  expect(fund.mock.calls).toEqual([[signedIn.csrf_token, requestId]]);
});

test('a late funding denial cannot block a new session for the same operator', async () => {
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'signOut').mockResolvedValue(undefined);
  jest.spyOn(api, 'signIn').mockResolvedValue({ ...signedIn, csrf_token: 'rotated' });
  const home = jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getAccount').mockResolvedValue(accountData);
  const { promise, reject } = Promise.withResolvers<void>();
  const fund = jest.spyOn(api, 'fundAccount').mockReturnValue(promise);
  await open();
  await screen.findByText('Atlas Comércio');
  await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
  await press('Fund account');
  await waitFor(() => expect(fund).toHaveBeenCalledWith(signedIn.csrf_token, requestId));
  await press('Sign out');
  await press('Operator');
  await press('Sign in');
  await screen.findByText('Atlas Comércio');
  expect(home.mock.calls.at(-1)?.[0]).toBe('rotated');
  await act(async () => reject(new api.ApiError(401)));
  expect(screen.getByText('Atlas Comércio')).toBeVisible();
  expect(screen.queryByText(/Your session changed/)).toBeNull();
  await press('Show amounts');
  expect(screen.getAllByText('R$ 200,00')).toHaveLength(2);
});

test('a dashboard arriving after logout cannot reappear', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'signOut').mockResolvedValue(undefined);
  const { promise: pending, resolve: finish } = Promise.withResolvers<api.Dashboard>();
  jest.spyOn(api, 'getDashboard').mockResolvedValueOnce(overview).mockReturnValueOnce(pending);
  await open();
  await press('Refresh');
  await press('Sign out');
  await screen.findByRole('button', { name: 'Operator' });
  await act(async () => { finish(overview); });
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
  expect(screen.getByRole('button', { name: 'Sign in' })).toBeDisabled();
});

test('a restored session shows Home when activation precedes listener registration', async () => {
  AppState.currentState = 'inactive';
  function ActivatingApp() {
    useLayoutEffect(() => { AppState.currentState = 'active'; }, []);
    return <Workspace />;
  }
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  await open(<ActivatingApp />);
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
});

test('an inactive launch keeps a restored session paused until activation', async () => {
  AppState.currentState = 'inactive';
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  const load = jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  await open();
  expect(await screen.findByText('Demo paused')).toBeVisible();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
  expect(load).not.toHaveBeenCalled();
  await changeState('active');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
  expect(load).toHaveBeenCalledTimes(1);
});

test.each([
  { ...signedIn.user, user_id: 'demo-002' },
  { ...signedIn.user, role: 'admin' as const },
])('resume blocks a changed restored actor ($user_id, $role) until sign-out', async user => {
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValueOnce({ ...signedIn, user }).mockResolvedValue(guest);
  const load = jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const signOut = jest.spyOn(api, 'signOut').mockResolvedValue(undefined);
  await open();
  await press('Show amounts');
  await changeState('background');
  await changeState('active');
  expect(await screen.findByText(/does not match your selection/)).toBeVisible();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
  expect(screen.queryByText(/R\$/)).toBeNull();
  expect(load).toHaveBeenCalledTimes(1);
  expect(signOut).not.toHaveBeenCalled();
  await press('Sign out');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(signOut).toHaveBeenCalledTimes(1);
});

test('same-user resume hides previous payees and balances until a fresh masked snapshot arrives', async () => {
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  const { promise, resolve } = Promise.withResolvers<api.Dashboard>();
  jest.spyOn(api, 'getDashboard').mockResolvedValueOnce({ ...overview, payments }).mockReturnValueOnce(promise);
  await open();
  await press('Show amounts');
  expect(screen.getByText('Previous recipient')).toBeVisible();
  expect(screen.getByText('R$ 13,57')).toBeVisible();
  await changeState('background');
  await changeState('active');
  expect(await screen.findByText('Loading account…')).toBeVisible();
  expect(screen.queryByText(/Previous recipient|R\$/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'Show amounts' })).toBeNull();

  await act(async () => resolve({
    account: { ...overview.account, posted_balance_centavos: '32104', available_balance_centavos: '32104' },
    payments: { ...payments, payments: [{ ...draft, payment_id: 'b', payee_name: 'Next recipient' }] },
  }));
  expect(await screen.findByText('Next recipient')).toBeVisible();
  expect(screen.queryByText(/Previous recipient|R\$/)).toBeNull();
  await press('Show amounts');
  expect(screen.getAllByText('R$ 321,04')).toHaveLength(2);
  expect(screen.queryByText('R$ 200,00')).toBeNull();
});

const draftId = 'b'.repeat(32);
const paymentCode = '00190000330000000000000000000000116700000001999';

async function openNewPayment() {
  const changeState = watchAppState();
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'searchPayments').mockResolvedValue(searchData);
  jest.spyOn(api, 'createDraft').mockResolvedValue(draftId);
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Payments' }));
  await press('New payment');
  await fireEvent.changeText(await screen.findByLabelText('Boleto code'), paymentCode);
  return changeState;
}

test('resuming during a backgrounded save loads the original saved draft without creating another', async () => {
  const changeState = await openNewPayment();
  const bill = { payee_name: 'Private payee', payee_document: '99000001000101', due_date: '2026-12-24', amount_centavos: '1999' };
  const save = Promise.withResolvers<string>();
  jest.spyOn(api, 'lookupBoleto').mockResolvedValue({ payment_code: paymentCode, source: 'typed', bill });
  jest.spyOn(api, 'saveDraft').mockReturnValue(save.promise);
  jest.spyOn(api, 'draftReceipt').mockResolvedValue(draftId);
  jest.spyOn(api, 'loadDraft').mockResolvedValue({
    draft_id: draftId, payment_id: draft.payment_id, payment_code: paymentCode, bill, expense_details: 'Server details',
  });
  await press('Check code');
  await press('Save draft');
  expect(api.saveDraft).toHaveBeenCalledTimes(1);
  expect(screen.getByText(bill.payee_name)).toBeVisible();
  await changeState('background');
  expect(screen.queryByText(bill.payee_name, { includeHiddenElements: true })).toBeNull();
  await changeState('active');
  await press('Resume draft');
  expect(api.draftReceipt).not.toHaveBeenCalled();
  await act(async () => save.resolve(draft.payment_id));
  expect(await screen.findByText('Saved draft')).toBeVisible();
  expect(screen.getByText('Server details')).toBeVisible();
  expect(api.draftReceipt).toHaveBeenCalledWith(requestId);
  expect(api.loadDraft).toHaveBeenCalledWith(draftId);
  expect(api.createDraft).toHaveBeenCalledTimes(1);
  expect(api.saveDraft).toHaveBeenCalledTimes(1);
});

async function resumeFromPicker() {
  const changeState = await openNewPayment();
  const picker = Promise.withResolvers<DocumentPickerResult>();
  const check = Promise.withResolvers<api.Session>();
  jest.mocked(getDocumentAsync).mockReturnValueOnce(picker.promise);
  jest.mocked(api.getSession).mockReturnValueOnce(check.promise);
  await press('Upload file');
  await changeState('background');
  expect(screen.getByText('Demo paused')).toBeVisible();
  expect(screen.queryByDisplayValue(paymentCode)).toBeNull();
  await changeState('active');
  await act(async () => picker.resolve({ canceled: true, assets: null }));
  expect(await screen.findByText('Checking your session…')).toBeVisible();
  expect(screen.queryByDisplayValue(paymentCode)).toBeNull();
  return check;
}

test('returning from the document picker restores the editor only after the same session is verified', async () => {
  const check = await resumeFromPicker();
  await act(async () => check.resolve(signedIn));
  expect(await screen.findByDisplayValue(paymentCode)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Check code' })).toBeEnabled();
  expect(api.createDraft).toHaveBeenCalledTimes(1);
});

test.each([
  { reason: 'changed user', result: { ...signedIn, user: { ...signedIn.user, user_id: 'demo-002' } }, notice: /does not match/ },
  { reason: 'rotated CSRF', result: { ...signedIn, csrf_token: 'rotated' }, notice: /Resume draft/ },
  { reason: 'failed session check', result: null, notice: /Cannot reach/ },
])('a $reason after picking a file closes the previous editor', async ({ result, notice }) => {
  const check = await resumeFromPicker();
  await act(async () => result ? check.resolve(result) : check.reject(new Error('offline')));
  expect(await screen.findByText(notice)).toBeVisible();
  expect(screen.queryByLabelText('Boleto code', { includeHiddenElements: true })).toBeNull();
  if (!result) {
    await press('Try again');
    expect(await screen.findByText('Resume draft')).toBeVisible();
  }
});

test('a payment API denial closes the editor and blocks access until revalidation', async () => {
  await openNewPayment();
  jest.spyOn(api, 'lookupBoleto').mockRejectedValue(new api.ApiError(401));
  await press('Check code');
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  expect(screen.queryByLabelText('Boleto code', { includeHiddenElements: true })).toBeNull();
  await press('Try again');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
});

test('same-user resume clears the submitted document before requesting fresh Payments', async () => {
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const document = '12.345.678/0001-90';
  const { promise, resolve } = Promise.withResolvers<api.PaymentResults>();
  const search = jest.spyOn(api, 'searchPayments').mockResolvedValueOnce(searchData)
    .mockResolvedValueOnce(searchData).mockReturnValue(promise);
  await open();
  await screen.findByText('Atlas Comércio');
  await fireEvent.press(screen.getByRole('tab', { name: 'Payments' }));
  await screen.findByText('No matching payments.');
  await fireEvent.changeText(screen.getByLabelText('Supplier or document'), document);
  await press('Search');
  await screen.findByText('No matching payments.');
  expect(search.mock.calls[1][1]).toEqual({ tab: 'overview', q: document });
  expect(screen.getByLabelText('Supplier or document')).toHaveDisplayValue(document);

  await changeState('background');
  expect(screen.queryByDisplayValue(document)).toBeNull();
  await changeState('active');
  await waitFor(() => expect(search).toHaveBeenCalledTimes(3));
  expect(search.mock.calls[2][1]).toEqual({ tab: 'overview' });
  expect(await screen.findByLabelText('Supplier or document')).toHaveDisplayValue('');
  expect(screen.queryByText(document)).toBeNull();
  expect(screen.queryByText('No matching payments.')).toBeNull();
  await act(async () => resolve({
    ...searchData, counts: payments.counts,
    payments: [{ ...draft, payee_name: 'Fresh recipient', payee_document: '123', batch_id: null,
      draft_id: 'draft-a', requester_user_id: signedIn.user.user_id, has_quote: false,
      schedule_paused: false, is_scheduled: false, source: 'manual', entry_channel: 'web',
      effective_settlement_date: null, rejection_code: null }],
  }));
  await fireEvent.press(await screen.findByRole('button', { name: /Fresh recipient/ }));
  expect(screen.getByText('Document: 123')).toBeVisible();
});

test('funding removes the previous Home snapshot before a delayed dashboard reload', async () => {
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getAccount').mockResolvedValue(accountData);
  jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const { promise, resolve } = Promise.withResolvers<api.Dashboard>();
  jest.spyOn(api, 'getDashboard').mockResolvedValueOnce({ ...overview, payments }).mockReturnValue(promise);
  const cache = await open(<Workspace />, Infinity);
  try {
    await screen.findByText('Previous recipient');
    await fireEvent.press(screen.getByRole('tab', { name: 'Account' }));
    await press('Fund account');
    expect(await screen.findByText('Account funded.')).toBeVisible();
    await fireEvent.press(screen.getByRole('tab', { name: 'Home' }));
    expect(await screen.findByText('Loading account…')).toBeVisible();
    expect(screen.queryByText('Previous recipient')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Show amounts' })).toBeNull();
    await act(async () => resolve({
      ...overview, account: { ...overview.account, posted_balance_centavos: '40000', available_balance_centavos: '40000' },
    }));
    await press('Show amounts');
    expect(screen.getAllByText('R$ 400,00')).toHaveLength(2);
  } finally {
    await screen.unmount();
    cache.clear();
  }
});

test('a delayed account read cannot replace Payments after a tab switch', async () => {
  const approver = { ...signedIn, user: { ...signedIn.user, role: 'approver' as const } };
  jest.spyOn(api, 'getSession').mockResolvedValue(approver);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const { promise, resolve } = Promise.withResolvers<api.AccountData>();
  const account = jest.spyOn(api, 'getAccount').mockReturnValue(promise);
  jest.spyOn(api, 'searchPayments').mockResolvedValue(searchData);
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Account' }));
  await fireEvent.press(await screen.findByRole('tab', { name: 'Payments' }));
  expect(await screen.findByLabelText('Supplier or document')).toBeVisible();
  expect(account.mock.calls[0][0].aborted).toBe(true);
  await act(async () => resolve({ ...overview.account, workspace_id: 'a'.repeat(32), entries: [] }));
  expect(screen.queryByText('Transaction history')).toBeNull();
  expect(screen.getByLabelText('Supplier or document')).toBeVisible();
});

test('resume revalidates the signed-in identity before showing any cached balance', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const changeState = watchAppState();
  await open();
  await press('Show amounts');
  await changeState('background');
  expect(screen.getByText('Demo paused')).toBeVisible();
  expect(screen.queryByText(/R\$/)).toBeNull();
  await changeState('active');
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
});
