import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import { Camera, type PermissionResponse } from 'expo-camera';
import { randomUUID } from 'expo-crypto';
import { getDocumentAsync, type DocumentPickerResult } from 'expo-document-picker';
import * as SecureStore from 'expo-secure-store';
import { useLayoutEffect } from 'react';
import { AppState, Platform } from 'react-native';

import Workspace from '../app/index';
import * as api from '../src/api';
import { pendingKey } from '../src/pending';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-crypto', () => ({
  randomUUID: jest.fn(),
  CryptoDigestAlgorithm: { SHA256: 'SHA-256' },
  digestStringAsync: async (_algorithm: string, value: string) =>
    jest.requireActual('node:crypto').createHash('sha256').update(value).digest('hex'),
}));
jest.mock('expo-camera', () => ({
  Camera: { requestCameraPermissionsAsync: jest.fn() },
  CameraView: jest.requireActual('react-native').View,
}));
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
  return async (state: 'inactive' | 'background' | 'active') => {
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
  jest.mocked(Camera.requestCameraPermissionsAsync).mockReset();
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

const barcode = '00096166700000100010000000000000000000000001';
const scannedLine = '00090000010000000000000000000018616670000010001';

test.each([
  { state: 'inactive', same: true },
  { state: 'inactive', same: false },
  { state: 'background', same: true },
  { state: 'background', same: false },
] as const)('camera permission returning from $state requires a verified session (same token: $same)', async ({ state, same }) => {
  const changeState = await openNewPayment();
  const grant = Promise.withResolvers<PermissionResponse>();
  const session = Promise.withResolvers<api.Session>();
  jest.mocked(Camera.requestCameraPermissionsAsync).mockReturnValueOnce(grant.promise);
  jest.mocked(api.getSession).mockReturnValueOnce(session.promise);
  const lookup = jest.spyOn(api, 'lookupBoleto').mockResolvedValue({
    payment_code: scannedLine, source: 'typed',
    bill: { payee_name: 'Papelaria Demo', payee_document: '00000000000002', due_date: '2026-12-21', amount_centavos: '10001' },
  });
  const save = jest.spyOn(api, 'saveDraft');
  await press('Scan barcode');
  await changeState(state);
  await act(async () => grant.resolve({ granted: true } as PermissionResponse));
  expect(screen.queryByTestId('boleto-camera', { includeHiddenElements: true })).toBeNull();
  await changeState('active');
  expect(await screen.findByText('Checking your session…')).toBeVisible();
  expect(screen.queryByTestId('boleto-camera', { includeHiddenElements: true })).toBeNull();
  await act(async () => session.resolve(same ? signedIn : { ...signedIn, csrf_token: 'rotated' }));
  if (!same) {
    await screen.findByText('Resume draft');
    expect(screen.queryByTestId('boleto-camera', { includeHiddenElements: true })).toBeNull();
    expect(screen.queryByText('Scan boleto')).toBeNull();
    expect(lookup).not.toHaveBeenCalled();
    return;
  }
  const camera = await screen.findByTestId('boleto-camera');
  expect(camera).toBeVisible();
  // A single rendered sample can produce several native detections before the modal closes.
  const deliver = camera.props.onBarcodeScanned;
  await act(() => {
    for (let i = 0; i < 10; i++) deliver({ type: 'itf14', data: barcode });
  });
  expect(await screen.findByText('Papelaria Demo')).toBeVisible();
  expect(screen.getByLabelText('Boleto code')).toHaveDisplayValue(scannedLine);
  expect(screen.getByText('Principal · R$ 100,01')).toBeVisible();
  expect(lookup.mock.calls).toEqual([[signedIn.csrf_token, draftId, { payment_code: scannedLine }]]);
  expect(screen.queryByTestId('boleto-camera')).toBeNull();
  expect(save).not.toHaveBeenCalled();
});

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
      draft_id: 'draft-a', requester_user_id: signedIn.user.user_id, designated_approver_id: null, has_quote: false,
      schedule_paused: false, is_scheduled: false, source: 'manual', entry_channel: 'web',
      effective_settlement_date: null, rejection_code: null }],
  }));
  await fireEvent.press(await screen.findByRole('button', { name: /Fresh recipient/ }));
  expect(screen.getByText('Document: 123')).toBeVisible();
});

const signer = { ...signedIn, user: { ...signedIn.user, user_id: 'demo-002', email: 'approver@clara.test', role: 'approver' } } as const;
const target = { kind: 'batch', id: 'run-1' } as const;
const task = { ...target, requester_email: preset.email, item_count: 1, total_centavos: '10210', effective_settlement_date: '2026-12-24' };
const inbox = {
  workspace_id: accountData.workspace_id, signer_user_id: signer.user.user_id, signer_email: signer.user.email, approvals: [task],
};
const pending: api.ApprovalDetail = {
  approval_rule: 'one_approver', can_retry: false, week_start: '2026-12-21',
  viewer_user_id: signer.user.user_id, viewer_role: signer.user.role, viewer_email: signer.user.email,
  ...task, approver_email: signer.user.email, requested_date: '2026-12-24', paid_centavos: null, quote_id: null,
  status: 'PENDING_APPROVAL', execution_enabled: true, schedule_enabled: false, schedule_paused: false,
  is_scheduled: false, locked: false, invalidated: false,
  items: [{ id: 'bill-1', payee_name: 'Papelaria', payee_document: '123', due_date: '2026-12-21',
    effective_due_date: '2026-12-21', principal_centavos: '10001',
    fine_centavos: '200', interest_centavos: '9', amount_centavos: '10210', status: 'PENDING_APPROVAL', rejection_code: null }],
};
const otp = { challenge_id: 'challenge-1', mock_code: '01234', expires_at_sp: '2026-12-24T12:02:00-03:00' };

async function reviewTask() {
  const saved = mockPendingStore();
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signer);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getApprovals').mockResolvedValue(inbox);
  jest.spyOn(api, 'getApproval').mockResolvedValue(pending);
  jest.spyOn(api, 'requestApprovalCode').mockResolvedValue(otp);
  jest.spyOn(api, 'confirmApproval').mockResolvedValue(undefined);
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Tasks' }));
  await fireEvent.press(await screen.findByTestId('task-batch-run-1'));
  expect(await screen.findByText('Papelaria')).toBeVisible();
  return { saved, changeState };
}

test.each(['admin', 'operator'] as const)('does not offer Tasks to an %s', async role => {
  jest.spyOn(api, 'getSession').mockResolvedValue({ ...signedIn, user: { ...signedIn.user, role } });
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  await open();
  await screen.findByText('Atlas Comércio');
  expect(screen.queryByRole('tab', { name: 'Tasks' })).toBeNull();
});

test.each([{ signer_user_id: 'another' }, { signer_email: 'backup@clara.test' }])(
  'an inbox for a changed signer hides private tasks before checking storage: %j', async changed => {
    mockPendingStore();
    jest.spyOn(api, 'getSession').mockResolvedValue(signer);
    jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
    jest.spyOn(api, 'getApprovals').mockResolvedValue({ ...inbox, ...changed });
    await open();
    await fireEvent.press(await screen.findByRole('tab', { name: 'Tasks' }));
    expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
    expect(screen.queryByTestId('task-batch-run-1')).toBeNull();
    expect(SecureStore.getItemAsync).not.toHaveBeenCalled();
  },
);

test.each([
  { viewer_role: 'admin' as const, viewer_user_id: 'admin', viewer_email: 'admin@clara.test' },
  { viewer_role: 'operator' as const, viewer_user_id: 'demo-001', viewer_email: preset.email },
  { viewer_user_id: 'backup' }, { viewer_email: 'backup@clara.test' },
])('blocks an authorized batch read from a different viewer: %j', async changed => {
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValue(signer);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getApprovals').mockResolvedValue(inbox);
  jest.spyOn(api, 'getApproval').mockResolvedValue({ ...pending, ...changed });
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Tasks' }));
  await fireEvent.press(await screen.findByTestId('task-batch-run-1'));
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  expect(screen.queryByText('Papelaria')).toBeNull();
  expect(screen.queryByText('Approve batch')).toBeNull();
  expect(SecureStore.getItemAsync).toHaveBeenCalledTimes(1); // Inbox only.
  expect(SecureStore.deleteItemAsync).not.toHaveBeenCalled();
});

test.each([401, 403])('a pre-handler %i releases a new decision so another can proceed after sign-in', async status => {
  const { saved } = await reviewTask();
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new api.ApiError(status, 'DECISION_NOT_STARTED'));
  await press('Approve batch');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText('Your session changed. Check access again.');
  expect(saved.size).toBe(0);
  const other = { ...task, id: 'run-2' };
  jest.mocked(api.getSession).mockResolvedValueOnce({ ...guest, presets: { ...guest.presets,
    approver: { ...preset, email: signer.user.email } } });
  jest.spyOn(api, 'signIn').mockResolvedValue({ ...signer, csrf_token: 'new-token' });
  jest.mocked(api.getApprovals).mockResolvedValue({ ...inbox, approvals: [task, other] });
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, ...other });
  await press('Try again');
  await press('Approver');
  await press('Sign in');
  await fireEvent.press(await screen.findByRole('tab', { name: 'Tasks' }));
  await fireEvent.press(await screen.findByTestId('task-batch-run-2'));
  await press('Reject');
  await fireEvent.press(screen.getByRole('radio', { name: 'Duplicate' }));
  const reject = jest.spyOn(api, 'rejectApproval').mockResolvedValue(undefined);
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, ...other, status: 'REJECTED' });
  await press('Confirm rejection');
  await screen.findByText('Batch result');
  expect(reject).toHaveBeenCalledWith('new-token', { kind: 'batch', id: 'run-2' }, 'DUPLICATE');
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
});

test.each([true, false])('a denial preserves existing uncertainty or an ambiguous new attempt (prior: %s)', async prior => {
  const { saved } = await reviewTask();
  if (prior) {
    jest.mocked(api.confirmApproval).mockRejectedValueOnce(new Error('interrupted'));
    await press('Approve batch');
    await press('Use mock code');
    await press('Confirm');
    await screen.findByText(/Decision not confirmed/);
  }
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new api.ApiError(401, prior ? 'DECISION_NOT_STARTED' : 'UNAUTHORIZED'));
  await press('Approve batch');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText('Your session changed. Check access again.');
  expect([...saved.values()]).toEqual(['batch:run-1']);
});

test('a pending read before a delayed approval commit cannot acknowledge the decision', async () => {
  const { saved } = await reviewTask();
  await press('Approve batch');
  expect(await screen.findByText('Batch ID: run-1')).toBeVisible();
  await press('Use mock code');
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new Error('response lost'));
  await press('Confirm');
  expect(await screen.findByText(/Decision not confirmed/)).toBeVisible();
  await press('Close');
  expect(await screen.findByText('Recover decision')).toBeVisible();
  expect([...saved.values()]).toEqual(['batch:run-1']);
  jest.mocked(api.getApprovals).mockResolvedValue({ ...inbox, approvals: [] });
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, status: 'SETTLED', paid_centavos: '10210',
    items: [{ ...pending.items[0], status: 'PAID' }] });
  await press('Refresh');
  await screen.findByText('No pending tasks.');
  await press('Recover decision');
  expect(await screen.findByText('Settled')).toBeVisible();
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual(['batch:run-1']);
  await press('Done');
  await screen.findByText('No pending tasks.');
  expect(saved.size).toBe(0);
});

test.each([true, false])('a forbidden recovery forgets only a verified reassignment (same session: %s)', async same => {
  const { saved } = await reviewTask();
  await press('Approve batch');
  await press('Use mock code');
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new Error('response lost'));
  jest.mocked(api.getApproval).mockRejectedValueOnce(new api.ApiError(403, 'FORBIDDEN'));
  if (!same) jest.mocked(api.getSession).mockResolvedValue({ ...signer, csrf_token: 'other',
    user: { ...signer.user, user_id: 'backup', email: 'backup@clara.test' } });
  await press('Confirm');
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  await waitFor(() => expect(api.getSession).toHaveBeenCalledTimes(2));
  expect([...saved.values()]).toEqual(same ? [] : ['batch:run-1']);
  expect(screen.queryByText('Papelaria')).toBeNull();
});

test('lost approval and status replies recover the original batch after resume without another confirmation', async () => {
  const { saved, changeState } = await reviewTask();
  await press('Approve batch');
  await press('Use mock code');
  expect(api.confirmApproval).not.toHaveBeenCalled();
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new Error('disconnected'));
  jest.mocked(api.getApproval).mockRejectedValueOnce(new Error('offline'));
  await press('Confirm');
  expect(await screen.findByText('Status unknown')).toBeVisible();
  expect([...saved.values()]).toEqual(['batch:run-1']);
  expect(api.confirmApproval).toHaveBeenCalledWith(signer.csrf_token, target, otp.challenge_id, otp.mock_code, 'approve');
  await changeState('background');
  jest.mocked(api.getApprovals).mockResolvedValue({ ...inbox, approvals: [] });
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, paid_centavos: '0', status: 'PROCESSING',
    items: [{ ...pending.items[0], status: 'PROCESSING' }] });
  await changeState('active');
  await press('Recover decision');
  expect(await screen.findByText('Paid before reversals: R$ 0,00')).toBeVisible();
  expect(api.getApproval).toHaveBeenLastCalledWith(target);
  const reconcile = jest.spyOn(api, 'reconcileApproval').mockResolvedValue(undefined);
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, paid_centavos: '10210', status: 'SETTLED',
    items: [{ ...pending.items[0], status: 'PAID' }] });
  await press('Check status');
  expect(reconcile).toHaveBeenCalledWith(signer.csrf_token, target);
  expect(await screen.findByText('Paid before reversals: R$ 102,10')).toBeVisible();
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  await press('Done');
  expect(await screen.findByText('No pending tasks.')).toBeVisible();
  expect(saved.size).toBe(0);
});

test('wrong codes stay editable; Back abandons the challenge and rejection needs an explicit reason', async () => {
  const { saved } = await reviewTask();
  const invalidate = jest.spyOn(api, 'invalidateApproval').mockResolvedValue(undefined);
  const reject = jest.spyOn(api, 'rejectApproval').mockResolvedValue(undefined);
  await press('Approve batch');
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new api.ApiError(400, 'INVALID_OTP', 'Wrong code.'));
  await fireEvent.changeText(screen.getByLabelText('5-digit code'), '12345');
  await press('Confirm');
  expect(await screen.findByText('Wrong code.')).toBeVisible();
  expect(saved.size).toBe(0);
  expect(screen.getByLabelText('5-digit code')).toHaveDisplayValue('');
  await press('Back to review');
  expect(invalidate).toHaveBeenCalledWith(signer.csrf_token, target, otp.challenge_id);
  await press('Reject');
  expect(screen.getByText('Batch ID: run-1')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Confirm rejection' })).toBeDisabled();
  await fireEvent.press(screen.getByRole('radio', { name: 'Duplicate' }));
  expect(reject).not.toHaveBeenCalled();
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, status: 'REJECTED',
    items: [{ ...pending.items[0], status: 'REJECTED', rejection_code: 'DUPLICATE' }] });
  await press('Confirm rejection');
  expect(await screen.findByText('Reason: Duplicate')).toBeVisible();
  expect(reject.mock.calls).toEqual([[signer.csrf_token, target, 'DUPLICATE']]);
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
});

test('a signer change while saving a recovery reference cannot send the code or restore the review', async () => {
  const { changeState } = await reviewTask();
  const save = Promise.withResolvers<void>();
  jest.mocked(SecureStore.setItemAsync).mockReturnValueOnce(save.promise);
  await press('Approve batch');
  await press('Use mock code');
  await press('Confirm');
  await waitFor(() => expect(SecureStore.setItemAsync).toHaveBeenCalled());
  await changeState('background');
  expect(screen.queryByDisplayValue(otp.mock_code, { includeHiddenElements: true })).toBeNull();
  jest.mocked(api.getSession).mockResolvedValue(signedIn);
  await changeState('active');
  await act(async () => save.resolve());
  expect(await screen.findByText(/does not match/)).toBeVisible();
  expect(api.confirmApproval).not.toHaveBeenCalled();
  expect(screen.queryByText('Papelaria')).toBeNull();
});

test('a decision denial removes the entire private workspace before another access check', async () => {
  await reviewTask();
  jest.mocked(api.requestApprovalCode).mockRejectedValueOnce(new api.ApiError(403));
  await press('Approve batch');
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  expect(screen.queryByRole('tab', { name: 'Tasks' })).toBeNull();
  expect(screen.queryByText('Papelaria')).toBeNull();
  await press('Try again');
  expect(await screen.findByText('Atlas Comércio')).toBeVisible();
  expect(api.getApproval).toHaveBeenCalledTimes(1);
});

const operatorView = {
  viewer_user_id: signedIn.user.user_id, viewer_role: signedIn.user.role, viewer_email: signedIn.user.email,
};
const run: api.WeeklyData = {
  ...operatorView, workspace_id: accountData.workspace_id, week_start: '2026-12-21', week_end: '2026-12-27',
  previous_week: '2026-12-14', next_week: '2026-12-28', today: '2026-12-24', requested_date: '2026-12-24',
  execution_enabled: true, schedule_enabled: false, excluded: [], selected: ['bill-1'],
  eligible: [{ bill_id: 'bill-1', payee_name: 'Papelaria', payee_document: '123', due_date: '2026-12-21',
    amount_centavos: '10001', reason: null }],
  review: { batch_id: target.id, requested_date: '2026-12-24', effective_settlement_date: '2026-12-24',
    total_centavos: '10210', stale: false, is_scheduled: false, retry_of_batch_id: null,
    quotes: [{ bill_id: 'bill-1', quote_centavos: '10210', fine_centavos: '200', interest_centavos: '9',
      message: null, rejection_code: null }] },
};
const previousRun = {
  ...run, week_start: '2026-12-14', week_end: '2026-12-20', previous_week: '2026-12-07', next_week: run.week_start,
  eligible: [{ ...run.eligible[0], due_date: '2026-12-14' }],
};
const batchDraft = { ...pending, ...operatorView, status: 'DRAFT', items: [{ ...pending.items[0], status: 'DRAFT' }] };
const requesterPending = { ...pending, ...operatorView, cancel_scope: 'a'.repeat(64) };
const savedSubmission = JSON.stringify({ id: target.id, challenge_id: otp.challenge_id });

async function openRun(data: api.WeeklyData | typeof api.getWeekly = run, saved = mockPendingStore()) {
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'getWeekly').mockImplementation(typeof data === 'function' ? data : async () => data);
  jest.spyOn(api, 'getApproval').mockResolvedValue(batchDraft);
  jest.spyOn(api, 'requestApprovalCode').mockResolvedValue(otp);
  jest.spyOn(api, 'confirmApproval').mockResolvedValue(undefined);
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Weekly' }));
  return { saved, changeState };
}

test.each(['approver', 'admin'] as const)('weekly commands are not exposed to %s', async role => {
  jest.spyOn(api, 'getSession').mockResolvedValue({ ...signer, user: { ...signer.user, role } });
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  await open();
  await screen.findByText('Atlas Comércio');
  expect(screen.queryByRole('tab', { name: 'Weekly' })).toBeNull();
});

test('the week and saved review belong to the authenticated operator, not another browser session', async () => {
  await openRun({ ...run, viewer_user_id: 'another-operator' });
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  expect(SecureStore.getItemAsync).not.toHaveBeenCalled();
  expect(screen.queryByText(/Papelaria/)).toBeNull();
});

test.each(['loading the receipt week', 'deleting its reference'])('resuming while %s restores the original batch without replaying review', async stage => {
  const saved = mockPendingStore();
  const key = pendingKey('review', run.workspace_id, signedIn.user.user_id);
  saved.set(key, requestId);
  const current = { ...run, review: null, selected: [], eligible: [] };
  const gate = Promise.withResolvers<void>();
  const deleting = stage === 'deleting its reference';
  if (deleting) jest.mocked(SecureStore.deleteItemAsync).mockImplementationOnce(async storageKey => {
    await gate.promise;
    saved.delete(storageKey);
  });
  const receipt = {
    action: 'review', applied: true, request_id: requestId, batch_id: target.id, week_start: previousRun.week_start,
  } as const;
  jest.spyOn(api, 'weeklyReceipt').mockResolvedValue(receipt);
  const post = jest.spyOn(api, 'reviewWeekly').mockResolvedValue(receipt);
  const { changeState } = await openRun(async week => {
    if (week !== previousRun.week_start) return current;
    if (!deleting) await gate.promise;
    return previousRun;
  }, saved);
  await waitFor(() => expect(api.getWeekly).toHaveBeenCalledWith(previousRun.week_start, expect.anything()));
  if (deleting) await waitFor(() => expect(SecureStore.deleteItemAsync).toHaveBeenCalledWith(key));
  expect(api.weeklyReceipt).toHaveBeenCalledWith(requestId);
  expect(saved.get(key)).toBe(requestId);

  await changeState('background');
  await act(async () => gate.resolve());
  expect(saved.get(key)).toBe(deleting ? undefined : requestId);
  await changeState('active');
  expect(await screen.findByRole('button', { name: 'View batch' })).toBeEnabled();
  expect(screen.getByText('Due 14/12/2026 – 20/12/2026')).toBeVisible();
  expect(screen.getByText('Total R$ 102,10')).toBeVisible();
  if (!deleting) expect(screen.getByText(/Recovered the original review/)).toBeVisible();
  await waitFor(() => expect(saved.has(key)).toBe(false));
  await press('View batch');
  expect(await screen.findByText('Batch ID: run-1')).toBeVisible();
  expect(post).not.toHaveBeenCalled();
  expect(api.requestApprovalCode).not.toHaveBeenCalled();
  expect(api.confirmApproval).not.toHaveBeenCalled();
});

test('a late Auto-ingest reply keeps the edited week until explicit Review', async () => {
  mockPendingStore();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'searchPayments').mockResolvedValue(searchData);
  const reply = Promise.withResolvers<void>();
  const ingest = jest.spyOn(api, 'ingestBills').mockReturnValue(reply.promise);
  const imported = { ...run.eligible[0], bill_id: 'bill-2', payee_name: 'Livraria' };
  const week = { ...run, eligible: [...run.eligible, imported] };
  const read = jest.spyOn(api, 'getWeekly').mockResolvedValue(week);
  const review = jest.spyOn(api, 'reviewWeekly').mockResolvedValue({
    action: 'review', applied: true, request_id: requestId, batch_id: 'edited', week_start: run.week_start,
  });
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Payments' }));
  await press('Auto-ingest');
  await waitFor(() => expect(ingest).toHaveBeenCalledTimes(1));
  await fireEvent.press(screen.getByRole('tab', { name: 'Weekly' }));
  await screen.findByRole('button', { name: 'View batch' });
  await press('Payment date');
  await fireEvent(screen.getByLabelText('Payment date picker'), 'valueChange', {}, new Date('2026-12-28T12:00:00Z'));
  if (Platform.OS === 'ios') await press('Set date');
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Livraria · bill-2' }));
  await act(async () => reply.resolve());
  expect(screen.getByText('2 selected')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'View batch' })).toBeNull();
  expect(read).toHaveBeenCalledTimes(1);
  const quote = run.review!.quotes[0];
  read.mockResolvedValue({ ...week, selected: ['bill-1', 'bill-2'], requested_date: '2026-12-28',
    review: { ...run.review!, batch_id: 'edited', requested_date: '2026-12-28', effective_settlement_date: '2026-12-28',
      total_centavos: '20420', quotes: [quote, { ...quote, bill_id: 'bill-2' }] } });
  await press('Review');
  expect(await screen.findByText('Effective settlement: 28/12/2026')).toBeVisible();
  expect(review.mock.calls).toEqual([[signedIn.csrf_token, {
    request_id: requestId, week_start: run.week_start, requested_date: '2026-12-28',
    bill_id: ['bill-1', 'bill-2'], prior_batch_id: target.id,
  }]]);
});

test('a replaced review cannot silently substitute another batch after saving', async () => {
  const { saved } = await openRun({ ...run, selected: [], review: null });
  const replaced = {
    action: 'review', applied: true, request_id: requestId, batch_id: 'prior-run', week_start: run.week_start,
  } as const;
  jest.spyOn(api, 'reviewWeekly').mockResolvedValue(replaced);
  jest.spyOn(api, 'weeklyReceipt').mockResolvedValue(replaced);
  jest.mocked(api.getWeekly).mockResolvedValue(run);
  await fireEvent.press(await screen.findByRole('checkbox', { name: 'Select all eligible boletos' }));
  await press('Review');
  expect(await screen.findByText(/no longer current/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'View batch' })).toBeNull();
  expect(api.requestApprovalCode).not.toHaveBeenCalled();
  await press('Try again');
  expect(await screen.findByRole('button', { name: 'View batch' })).toBeEnabled();
  expect(saved.has(pendingKey('review', run.workspace_id, signedIn.user.user_id))).toBe(false);
  expect(api.reviewWeekly).toHaveBeenCalledTimes(1);
});

async function loseConfirmation() {
  await press('View batch');
  await press('Submit batch');
  expect(await screen.findByText(/Submit to approver@clara.test/)).toBeVisible();
  await press('Use mock code');
  expect(api.confirmApproval).not.toHaveBeenCalled();
  jest.mocked(api.confirmApproval).mockRejectedValueOnce(new Error('connection lost'));
}

async function interruptSubmission() {
  const { saved, changeState } = await openRun();
  await loseConfirmation();
  await press('Confirm');
  expect(await screen.findByText(/Decision not confirmed/)).toBeVisible();
  expect([...saved.values()]).toEqual([savedSubmission]);
  return { saved, changeState };
}

test('an interrupted submission recovers the operator result without replaying or showing approval controls', async () => {
  const { saved, changeState } = await interruptSubmission();
  await changeState('background');
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: null, selected: [], eligible: [] });
  jest.mocked(api.getApproval).mockResolvedValue(requesterPending);
  await changeState('active');
  await press('Recover submission');
  expect(await screen.findByText(/Waiting for the designated approver/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /Approve batch|Reject|Submit batch/ })).toBeNull();
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  expect(api.confirmApproval).toHaveBeenCalledWith(signedIn.csrf_token, target, otp.challenge_id, otp.mock_code, 'submit');
  await press('Done');
  expect(await screen.findByText('No eligible boletos are due this week.')).toBeVisible();
  expect(saved.size).toBe(0);
});

test('a newly reviewed batch with lost confirmation and status resumes directly into submission recovery', async () => {
  const { changeState } = await openRun({ ...run, selected: [], review: null });
  const review = jest.spyOn(api, 'reviewWeekly').mockResolvedValue({
    action: 'review', applied: true, request_id: requestId, batch_id: target.id, week_start: run.week_start,
  });
  jest.mocked(api.getWeekly).mockResolvedValue(run);
  await fireEvent.press(await screen.findByRole('checkbox', { name: 'Select all eligible boletos' }));
  await press('Review');
  await loseConfirmation();
  jest.mocked(api.getApproval).mockRejectedValueOnce(new Error('offline')).mockResolvedValue(requesterPending);
  await press('Confirm');
  await screen.findByText('Status unknown');
  await changeState('background');
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: null, selected: [], eligible: [] });
  await changeState('active');
  expect(await screen.findByRole('button', { name: 'Recover submission' })).toBeEnabled();
  expect(screen.queryByText(/no longer current/)).toBeNull();
  await press('Recover submission');
  expect(await screen.findByText(/Waiting for the designated approver/)).toBeVisible();
  expect(api.getApproval).toHaveBeenLastCalledWith(target);
  expect(review).toHaveBeenCalledTimes(1);
  expect(api.requestApprovalCode).toHaveBeenCalledTimes(1);
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
});

test('a pre-update submission without a challenge ID can be abandoned only after verified expiry', async () => {
  const saved = mockPendingStore();
  const key = pendingKey('batch', run.workspace_id, signedIn.user.user_id);
  saved.set(key, 'batch:run-1');
  await openRun({ ...run, review: null, selected: [], eligible: [] }, saved);
  const invalidate = jest.spyOn(api, 'invalidateApproval').mockResolvedValue(undefined);
  const read = jest.mocked(api.getApproval).mockResolvedValue({ ...batchDraft, submission_code_active: true });
  await press('Recover submission');
  await screen.findByText(/Decision not confirmed/);
  expect(read).toHaveBeenCalledWith(target);
  expect(screen.queryByRole('button', { name: 'Submit batch' })).toBeNull();

  read.mockClear();
  await press('Abandon submission');
  expect(await screen.findByRole('alert')).toHaveTextContent(/still active/);
  expect(read).toHaveBeenCalledWith(target);
  expect(saved.get(key)).toBe('batch:run-1');
  expect(screen.getByRole('button', { name: 'Abandon submission' })).toBeEnabled();

  read.mockClear().mockResolvedValue({ ...batchDraft, submission_code_active: false });
  await press('Abandon submission');
  await screen.findByText('No eligible boletos are due this week.');
  expect(read).toHaveBeenCalledWith(target);
  expect(saved.size).toBe(0);
  expect(screen.queryByText('Recover submission')).toBeNull();
  expect(SecureStore.setItemAsync).not.toHaveBeenCalled();
  expect(invalidate).not.toHaveBeenCalled();
  expect(api.confirmApproval).not.toHaveBeenCalled();
});

test('when confirmation wins, forbidden invalidation locks the workspace but preserves the accepted result', async () => {
  const { saved } = await interruptSubmission();
  const invalidate = jest.spyOn(api, 'invalidateApproval').mockRejectedValueOnce(new api.ApiError(403, 'FORBIDDEN'));
  jest.mocked(api.getApproval).mockResolvedValue(requesterPending);
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: null, selected: [], eligible: [] });
  await press('Abandon submission');
  expect(await screen.findByText('Your session changed. Check access again.')).toBeVisible();
  expect(invalidate).toHaveBeenCalledWith(signedIn.csrf_token, target, otp.challenge_id);
  expect(screen.queryByRole('tab', { name: 'Weekly' })).toBeNull();
  expect([...saved.values()]).toEqual([savedSubmission]);

  await press('Try again');
  await fireEvent.press(await screen.findByRole('tab', { name: 'Weekly' }));
  await press('Recover submission');
  expect(await screen.findByText(/Waiting for the designated approver/)).toBeVisible();
  expect(api.getApproval).toHaveBeenLastCalledWith(target);
  expect([...saved.values()]).toEqual([savedSubmission]);
  await press('Done');
  await screen.findByText('No eligible boletos are due this week.');
  expect(saved.size).toBe(0);
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
});

test('abandoning a lost submission releases another batch only after invalidation and a fresh draft read', async () => {
  const invalidate = jest.spyOn(api, 'invalidateApproval').mockResolvedValue(undefined);
  const { saved } = await interruptSubmission();
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: null, selected: [], eligible: [] });
  await press('Close');
  await screen.findByText('No eligible boletos are due this week.');
  await press('Recover submission');
  await screen.findByText(/Decision not confirmed/);
  expect(screen.queryByRole('button', { name: 'Submit batch' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Check status' })).toBeEnabled();
  expect(invalidate).not.toHaveBeenCalled();

  const fresh = Promise.withResolvers<api.ApprovalDetail>();
  const read = jest.mocked(api.getApproval).mockClear().mockReturnValueOnce(fresh.promise);
  await press('Abandon submission');
  await waitFor(() => expect(read).toHaveBeenCalledWith(target));
  expect(invalidate.mock.calls).toEqual([[signedIn.csrf_token, target, otp.challenge_id]]);
  expect(invalidate.mock.invocationCallOrder[0]).toBeLessThan(read.mock.invocationCallOrder[0]);
  expect([...saved.values()]).toEqual([savedSubmission]);
  await act(async () => fresh.resolve(batchDraft));
  await screen.findByText('No eligible boletos are due this week.');
  expect(saved.size).toBe(0);
  expect(screen.queryByText('Recover submission')).toBeNull();

  const other = { ...target, id: 'run-2' };
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: { ...run.review!, batch_id: other.id } });
  read.mockResolvedValueOnce({ ...batchDraft, ...other }).mockResolvedValue({ ...requesterPending, ...other });
  jest.mocked(api.requestApprovalCode).mockResolvedValue({ ...otp, challenge_id: 'challenge-2' });
  await press('Refresh');
  await press('View batch');
  await press('Submit batch');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText(/Waiting for the designated approver/);
  expect(api.confirmApproval).toHaveBeenCalledTimes(2);
  expect(api.confirmApproval).toHaveBeenLastCalledWith(signedIn.csrf_token, other, 'challenge-2', otp.mock_code, 'submit');
});

test('a lost status read after invalidation preserves recovery until the operator acknowledges the submitted result', async () => {
  jest.spyOn(api, 'invalidateApproval').mockResolvedValue(undefined);
  const { saved } = await interruptSubmission();
  jest.mocked(api.getApproval).mockRejectedValueOnce(new Error('offline'));
  await press('Abandon submission');
  expect(await screen.findByRole('alert')).toHaveTextContent(/Could not verify/);
  expect([...saved.values()]).toEqual([savedSubmission]);
  await press('Close');
  await press('Recover submission');
  await screen.findByText(/Decision not confirmed/);
  jest.mocked(api.getApproval).mockResolvedValue(requesterPending);
  await press('Abandon submission');
  await screen.findByText(/Waiting for the designated approver/);
  expect([...saved.values()]).toEqual([savedSubmission]);
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  await press('Done');
  await screen.findByText('Weekly run');
  expect(saved.size).toBe(0);
});

test('Done releases the saved submission of a superseded unsubmitted review for the next draft', async () => {
  const saved = mockPendingStore();
  const key = pendingKey('batch', run.workspace_id, signedIn.user.user_id);
  saved.set(key, savedSubmission);
  const next = { ...target, id: 'run-2' };
  await openRun({ ...run, review: { ...run.review!, batch_id: next.id } }, saved);
  jest.mocked(api.getApproval)
    .mockResolvedValueOnce({ ...batchDraft, status: 'CANCELED', items: [{ ...batchDraft.items[0], status: 'CANCELED' }] })
    .mockResolvedValueOnce({ ...batchDraft, ...next })
    .mockResolvedValue({ ...requesterPending, ...next });
  await press('Recover submission');
  expect((await screen.findAllByText('Canceled'))[0]).toBeVisible();
  expect(api.getApproval).toHaveBeenCalledWith(target);
  expect(saved.get(key)).toBe(savedSubmission);
  await press('Done');
  await press('View batch');
  expect(saved.has(key)).toBe(false);
  expect(await screen.findByText('Batch ID: run-2')).toBeVisible();
  jest.mocked(api.requestApprovalCode).mockResolvedValue({ ...otp, challenge_id: 'challenge-2' });
  await press('Submit batch');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText(/Waiting for the designated approver/);
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  expect(api.confirmApproval).toHaveBeenCalledWith(signedIn.csrf_token, next, 'challenge-2', otp.mock_code, 'submit');
});

test('Done acknowledges a recovered submission but keeps an uncertain cancellation of the same batch', async () => {
  const { saved } = await interruptSubmission();
  const other = { ...target, id: 'run-2' };
  jest.mocked(api.getWeekly).mockResolvedValue({ ...run, review: { ...run.review!, batch_id: other.id } });
  jest.mocked(api.getApproval).mockResolvedValue(requesterPending);
  const cancel = jest.spyOn(api, 'cancelBatch').mockRejectedValue(new Error('response lost'));
  await press('Close');
  await press('Recover submission');
  expect(await screen.findByText(/Waiting for the designated approver/)).toBeVisible();
  await press('Cancel batch');
  await press('Confirm cancellation');
  expect(await screen.findByText(/Decision not confirmed/)).toBeVisible();
  expect([...saved.values()]).toEqual([savedSubmission, 'batch:run-1']);
  await press('Done');
  await screen.findByRole('button', { name: 'View batch' });
  const cancelKey = pendingKey('cancel', run.workspace_id, signedIn.user.user_id, target.id);
  expect([...saved]).toEqual([[cancelKey, 'batch:run-1']]);
  expect(screen.queryByText('Recover submission')).toBeNull();
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);

  jest.mocked(api.getApproval).mockResolvedValueOnce({ ...batchDraft, ...other })
    .mockResolvedValue({ ...requesterPending, ...other });
  jest.mocked(api.requestApprovalCode).mockResolvedValue({ ...otp, challenge_id: 'challenge-2' });
  await press('View batch');
  await press('Submit batch');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText(/Waiting for the designated approver/);
  expect(api.confirmApproval).toHaveBeenCalledTimes(2);
  expect(api.confirmApproval).toHaveBeenLastCalledWith(signedIn.csrf_token, other, 'challenge-2', otp.mock_code, 'submit');
  expect(cancel.mock.calls).toEqual([[signedIn.csrf_token, requesterPending]]);
  expect(saved.get(cancelKey)).toBe('batch:run-1');
});

test('a lost cancellation stays separate from a lost submission until the canceled result is acknowledged', async () => {
  const { saved } = await interruptSubmission();
  await press('Close');
  await screen.findByText('Recover submission');
  const other = { ...batchDraft, id: 'earlier', is_scheduled: true, schedule_enabled: true, status: 'SCHEDULED',
    cancel_scope: 'b'.repeat(64), items: [{ ...batchDraft.items[0], status: 'SCHEDULED' }] };
  jest.spyOn(api, 'searchPayments').mockResolvedValue({ ...searchData, payments: [{
    ...draft, batch_id: other.id, draft_id: 'member', requester_user_id: signedIn.user.user_id,
    payee_document: '123', designated_approver_id: signer.user.user_id, is_scheduled: true, has_quote: true,
    source: 'typed', entry_channel: 'web', status: 'SCHEDULED', rejection_code: null,
    effective_settlement_date: other.effective_settlement_date,
  }] });
  const cancel = jest.spyOn(api, 'cancelBatch').mockRejectedValue(new Error('response lost'));
  jest.mocked(api.getApproval).mockResolvedValue(other);
  await fireEvent.press(screen.getByRole('tab', { name: 'Payments' }));
  await fireEvent.press(await screen.findByRole('button', { name: /^Previous recipient,/ }));
  await press('View batch');
  await press('Cancel batch');
  await press('Confirm cancellation');
  expect(await screen.findByText(/Decision not confirmed/)).toBeVisible();
  expect([...saved.values()]).toEqual([savedSubmission, 'batch:earlier']);
  await press('Close');
  await screen.findByTestId('payment-search');
  await fireEvent.press(await screen.findByRole('button', { name: /^Previous recipient,/ }));
  await press('View batch');
  expect(await screen.findByText(/Decision not confirmed/)).toBeVisible();
  expect(screen.getByText(/Scheduled for 08:00/)).toBeVisible();
  expect([...saved.values()]).toEqual([savedSubmission, 'batch:earlier']);
  jest.mocked(api.getApproval).mockResolvedValueOnce({ ...other, cancel_scope: undefined, status: 'CANCELED',
    items: [{ ...other.items[0], status: 'CANCELED' }] }).mockResolvedValue(batchDraft);
  await press('Check status');
  expect((await screen.findAllByText('Canceled'))[0]).toBeVisible();
  expect([...saved.values()]).toEqual([savedSubmission, 'batch:earlier']);
  expect(cancel.mock.calls).toEqual([[signedIn.csrf_token, other]]);
  await press('Done');
  await screen.findByTestId('payment-search');
  expect([...saved.values()]).toEqual([savedSubmission]);
  await fireEvent.press(screen.getByRole('tab', { name: 'Weekly' }));
  await press('Recover submission');
  expect(await screen.findByText('Batch ID: run-1')).toBeVisible();
  expect(api.confirmApproval).toHaveBeenCalledTimes(1);
  expect(api.getApproval).toHaveBeenLastCalledWith(target);
});

test('a requester must confirm cancellation separately and cannot cancel by closing the dialog', async () => {
  await openRun();
  jest.mocked(api.getApproval).mockResolvedValue(requesterPending);
  const cancel = jest.spyOn(api, 'cancelBatch').mockResolvedValue(undefined);
  await press('View batch');
  await press('Cancel batch');
  await press('Back to review');
  await press('Cancel batch');
  expect(cancel).not.toHaveBeenCalled();
  jest.mocked(api.getApproval).mockResolvedValue({ ...pending, ...operatorView, status: 'CANCELED',
    items: [{ ...pending.items[0], status: 'CANCELED' }] });
  await press('Confirm cancellation');
  expect(await screen.findByText('Batch result')).toBeVisible();
  expect(cancel.mock.calls).toEqual([[signedIn.csrf_token, requesterPending]]);
  expect(api.confirmApproval).not.toHaveBeenCalled();
});

test('cancel retries confirms only the pending noon amount, excluding paid and unresolved boletos', async () => {
  await openRun();
  const item = pending.items[0];
  const processing = {
    ...pending, ...operatorView, status: 'PROCESSING', is_scheduled: true, schedule_enabled: true,
    cancel_scope: 'c'.repeat(64), total_centavos: '30210', paid_centavos: '10210',
    items: [
      { ...item, status: 'PAID' },
      { ...item, id: 'bill-2', status: 'PROCESSING' },
      { ...item, id: 'bill-3', status: 'RETRY_SCHEDULED', principal_centavos: '9581', amount_centavos: '9790' },
    ],
  };
  jest.mocked(api.getApproval).mockResolvedValue(processing);
  const cancel = jest.spyOn(api, 'cancelBatch').mockResolvedValue(undefined);
  await press('View batch');
  await press('Cancel retries');
  expect(await screen.findByText('Pending noon retries · 1 boleto')).toBeVisible();
  expect(screen.getByText('R$ 97,90')).toBeVisible();
  expect(screen.queryByText(/Entire batch|3 boletos/)).toBeNull();
  expect(screen.queryByText('R$ 302,10')).toBeNull();
  expect(cancel).not.toHaveBeenCalled();
  await press('Confirm cancellation');
  await waitFor(() => expect(cancel.mock.calls).toEqual([[signedIn.csrf_token, processing]]));
  expect(api.confirmApproval).not.toHaveBeenCalled();
});

const failedRun = { ...pending, ...operatorView, week_start: previousRun.week_start, status: 'FAILED', can_retry: true,
  items: [{ ...pending.items[0], status: 'FAILED', rejection_code: 'INVALID_PAYEE_DATA' }] };
const replacement = { ...previousRun, review: {
  ...run.review!, batch_id: 'new-batch', retry_of_batch_id: target.id, retry_eligible_ids: ['bill-1'],
} };

test('a retry from Payments survives backgrounding during acknowledgment of the previous week’s failed batch', async () => {
  const saved = mockPendingStore();
  const key = pendingKey('batch', run.workspace_id, signedIn.user.user_id);
  saved.set(key, savedSubmission);
  const gate = Promise.withResolvers<void>();
  const changeState = watchAppState();
  jest.spyOn(api, 'getSession').mockResolvedValue(signedIn);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  jest.spyOn(api, 'searchPayments').mockResolvedValue({ ...searchData, payments: [{
    ...draft, batch_id: target.id, draft_id: 'member', requester_user_id: signedIn.user.user_id,
    payee_document: '123', designated_approver_id: signer.user.user_id, is_scheduled: false, has_quote: true,
    source: 'typed', entry_channel: 'web', status: 'FAILED', rejection_code: 'INVALID_PAYEE_DATA',
    effective_settlement_date: failedRun.effective_settlement_date,
  }] });
  const week_start = previousRun.week_start;
  const read = jest.spyOn(api, 'getWeekly').mockImplementation(async week => week === week_start ? replacement : run);
  jest.spyOn(api, 'getApproval').mockResolvedValueOnce(failedRun)
    .mockResolvedValue({ ...batchDraft, week_start, id: 'new-batch' });
  const retry = jest.spyOn(api, 'retryBatch').mockResolvedValue({ batch_id: 'new-batch', week_start });
  await open();
  await fireEvent.press(await screen.findByRole('tab', { name: 'Payments' }));
  await fireEvent.press(await screen.findByRole('button', { name: /^Previous recipient,/ }));
  await press('View batch');
  jest.mocked(SecureStore.deleteItemAsync).mockImplementationOnce(async storageKey => {
    await gate.promise;
    saved.delete(storageKey);
  });
  await press('Review failed items');
  await waitFor(() => expect(SecureStore.deleteItemAsync).toHaveBeenCalledWith(key));
  expect(saved.get(key)).toBe(savedSubmission);
  await changeState('background');
  await act(async () => gate.resolve());
  expect(saved.has(key)).toBe(false);
  await changeState('active');
  expect(await screen.findByText(/Retry only failed items from batch run-1/)).toBeVisible();
  expect(read).toHaveBeenLastCalledWith(week_start, expect.anything());
  expect(screen.getByText('Due 14/12/2026 – 20/12/2026')).toBeVisible();
  await press('View batch');
  expect(await screen.findByText('Batch ID: new-batch')).toBeVisible();
  expect(api.getApproval).toHaveBeenLastCalledWith({ kind: 'batch', id: 'new-batch' });
  expect(retry.mock.calls).toEqual([[signedIn.csrf_token, target.id]]);
});

test('resuming during a retry reloads the previous week’s replacement review without replaying the retry', async () => {
  const week_start = previousRun.week_start;
  const { changeState } = await openRun(async week => week === week_start ? previousRun : { ...run, review: null, selected: [] });
  await press('Previous week');
  jest.mocked(api.getApproval).mockResolvedValue(failedRun);
  const retry = jest.spyOn(api, 'retryBatch').mockResolvedValue({ batch_id: 'new-batch', week_start });
  await press('View batch');
  const delayed = Promise.withResolvers<api.WeeklyData>();
  const read = jest.mocked(api.getWeekly).mockClear().mockReturnValueOnce(delayed.promise)
    .mockImplementation(async week => week === week_start ? replacement : run);
  await press('Review failed items');
  await waitFor(() => expect(read).toHaveBeenCalledWith(week_start, expect.anything()));
  await changeState('background');
  await act(async () => delayed.resolve(replacement));
  const session = Promise.withResolvers<typeof signedIn>();
  jest.mocked(api.getSession).mockReturnValueOnce(session.promise);
  await changeState('active');
  expect(read).toHaveBeenCalledTimes(1);
  await act(async () => session.resolve(signedIn));
  expect(await screen.findByText(/Retry only failed items from batch run-1/)).toBeVisible();
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.getByText('Due 14/12/2026 – 20/12/2026')).toBeVisible();
  jest.mocked(api.getApproval).mockResolvedValue({ ...batchDraft, week_start, id: 'new-batch' });
  await press('View batch');
  expect(await screen.findByText('Batch ID: new-batch')).toBeVisible();
  expect(retry.mock.calls).toEqual([[signedIn.csrf_token, target.id]]);
  expect(api.requestApprovalCode).not.toHaveBeenCalled();
  expect(api.confirmApproval).not.toHaveBeenCalled();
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
