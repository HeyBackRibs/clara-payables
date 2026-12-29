import { act, fireEvent, render, screen, waitFor } from '@testing-library/react-native';
import * as SecureStore from 'expo-secure-store';
import { AppState } from 'react-native';

import * as api from '../src/api';
import { PaymentFlow } from '../src/PaymentFlow';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-crypto', () => ({ randomUUID: () => 'c969859a-110f-4c5d-9ce0-831c87cf1185' }));
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn(), deleteItemAsync: jest.fn() }));

const props = {
  user: { user_id: 'demo-001', company_name: 'Atlas Comércio', email: 'operator@clara.test', role: 'operator' as const },
  token: 'csrf', workspaceId: 'a'.repeat(32), row: null, scheduleEnabled: true,
  onClose: jest.fn(), onAccessDenied: jest.fn(), onPicking: jest.fn(), visible: true,
};
const draftId = 'b'.repeat(32);
const payment_id = 'd184808c-b26b-471c-8402-4093b2bc2e4c';
const payment_code = '00190000330000000000000000000000116700000001999';
const supplier = { payee_name: 'São Bento', payee_document: '99000001000101', due_date: '2026-12-24' };
const bill = { ...supplier, amount_centavos: '1999' };
const quote: api.Quote = {
  ...supplier, payment_id, quote_id: 'quote-1', effective_due_date: supplier.due_date, requested_date: '2026-12-23',
  settlement_date: '2026-12-23', is_scheduled: false, cutoff_rolled: false, principal_centavos: '1999',
  quote_centavos: '1999', fine_centavos: '0', interest_centavos: '0', days_late: 0, interest_days: 0,
};
const challenge: api.Challenge = {
  ...quote, amount_centavos: '1999', challenge_id: 'challenge-1', mock_code: '01234',
  expires_at_sp: '2026-12-23T09:02:00-03:00', approval_rule: 'one_approver', approver_email: 'approver@clara.test',
  execution_enabled: true, schedule_enabled: true, schedule_paused: false,
};

const saved = new Map<string, string>();
const initialState = AppState.currentState;
beforeEach(() => {
  AppState.currentState = 'active';
  saved.clear();
  jest.mocked(SecureStore.getItemAsync).mockImplementation(async key => saved.get(key) ?? null);
  jest.mocked(SecureStore.setItemAsync).mockImplementation(async (key, value) => { saved.set(key, value); });
  jest.mocked(SecureStore.deleteItemAsync).mockImplementation(async key => { saved.delete(key); });
  jest.spyOn(api, 'createDraft').mockResolvedValue(draftId);
  jest.spyOn(api, 'lookupBoleto').mockResolvedValue({
    payment_code, source: 'typed', bill: null, encoded_amount_centavos: '1999',
    demo: { ...bill, settlement_date: quote.settlement_date, expense_details: 'Supplies' },
  });
  jest.spyOn(api, 'saveDraft').mockResolvedValue(payment_id);
  jest.spyOn(api, 'quoteDraft').mockResolvedValue(quote);
  jest.spyOn(api, 'issueCode').mockResolvedValue(challenge);
  jest.spyOn(api, 'confirmPayment').mockResolvedValue({ payment_id, status: 'PENDING_APPROVAL', schedule_paused: false });
});

afterEach(() => {
  AppState.currentState = initialState;
  jest.restoreAllMocks();
  jest.clearAllMocks();
});

async function press(name: string) {
  await fireEvent.press(await screen.findByRole('button', { name }));
}

async function review() {
  await render(<PaymentFlow {...props} />);
  await press('Auto-fill');
  await press('Pay now');
}

test('one tap on Pay now after Auto-fill reviews the total; only explicit confirmation submits for approval', async () => {
  const lateQuote = {
    ...quote, requested_date: '2026-12-28', settlement_date: '2026-12-28', days_late: 4,
    fine_centavos: '40', interest_centavos: '3', interest_days: 4, quote_centavos: '2042',
  };
  const lateChallenge = {
    ...challenge, ...lateQuote, amount_centavos: lateQuote.quote_centavos, expires_at_sp: '2026-12-28T09:02:00-03:00',
  };
  jest.mocked(api.quoteDraft).mockResolvedValueOnce(lateQuote);
  jest.mocked(api.issueCode).mockResolvedValueOnce(lateChallenge);
  await review();
  expect(await screen.findByText('Review payment')).toBeVisible();
  expect(screen.getByText('Pay now · Total requested')).toBeVisible();
  expect(screen.getByText('R$ 20,42')).toBeVisible();
  expect(api.saveDraft).toHaveBeenCalledWith(props.token, draftId, { ...bill, payment_code, expense_details: 'Supplies' });
  expect(api.quoteDraft).toHaveBeenCalledWith(props.token, draftId, payment_code, { timing: 'now' });
  expect(api.issueCode).not.toHaveBeenCalled();
  expect(api.confirmPayment).not.toHaveBeenCalled();
  await press('Continue to confirmation');
  expect(api.issueCode).toHaveBeenCalledWith(props.token, lateQuote);
  await press('Use mock code');
  await fireEvent(screen.getByLabelText('5-digit code'), 'submitEditing');
  expect(api.confirmPayment).not.toHaveBeenCalled();
  await press('Confirm');
  expect(await screen.findByText('Pending approval')).toBeVisible();
  expect(api.confirmPayment).toHaveBeenCalledTimes(1);
  expect(api.confirmPayment).toHaveBeenCalledWith(props.token, lateChallenge, '01234');
  await press('Done');
  expect(props.onClose).toHaveBeenCalledTimes(1);
  expect(saved.size).toBe(0);
});

test('lost confirmation and status responses recover the original payment after restart without replay', async () => {
  const response = Promise.withResolvers<api.PaymentOutcome>();
  jest.mocked(api.confirmPayment).mockReturnValueOnce(response.promise);
  const status = jest.spyOn(api, 'paymentStatusById').mockRejectedValueOnce(new TypeError('offline'))
    .mockResolvedValue({ payment_id, status: 'PROCESSING', schedule_paused: false });
  const reconcile = jest.spyOn(api, 'reconcilePayment').mockResolvedValue({ payment_id, status: 'PAID', schedule_paused: false });
  await review();
  await press('Continue to confirmation');
  await press('Use mock code');
  await press('Confirm');
  expect(api.confirmPayment).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual([payment_id]);
  await act(async () => { response.reject(new TypeError('connection lost')); });
  expect(await screen.findByText('Status unknown')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Confirm' })).toBeNull();
  expect(status).toHaveBeenCalledTimes(1);
  await screen.unmount();
  await render(<PaymentFlow {...props} />);
  expect(await screen.findByText('Processing')).toBeVisible();
  expect(status.mock.calls.map(([id]) => id)).toEqual([payment_id, payment_id]);
  expect(reconcile).not.toHaveBeenCalled();
  await press('Check status');
  expect(reconcile).toHaveBeenCalledWith(props.token, payment_id);
  expect(await screen.findByText('Paid')).toBeVisible();
  await press('Done');
  expect(saved.size).toBe(0);
  expect(api.createDraft).toHaveBeenCalledTimes(1);
  expect(api.confirmPayment).toHaveBeenCalledTimes(1);
});

test('viewing and canceling another payment does not consume the interrupted submission', async () => {
  await review();
  await press('Continue to confirmation');
  await press('Use mock code');
  await press('Confirm');
  await screen.findByText('Pending approval');
  await screen.unmount();

  const other: api.PaymentRow = {
    ...supplier, payee_name: 'Other supplier', payment_id: 'other', amount_centavos: '3000',
    status: 'SCHEDULED', is_scheduled: true, schedule_paused: true, source: 'typed', entry_channel: 'web',
    effective_settlement_date: '2026-12-30', rejection_code: null, batch_id: null, draft_id: 'second',
    requester_user_id: props.user.user_id, designated_approver_id: null, has_quote: true,
  };
  const status = jest.spyOn(api, 'paymentStatusById')
    .mockResolvedValueOnce({ payment_id: 'other', status: 'SCHEDULED', schedule_paused: true })
    .mockResolvedValueOnce({ payment_id, status: 'PENDING_APPROVAL', schedule_paused: false });
  const cancel = jest.spyOn(api, 'cancelPayment')
    .mockResolvedValue({ payment_id: 'other', status: 'CANCELED', schedule_paused: true });
  await render(<PaymentFlow {...props} row={other} />);
  expect(await screen.findByText('Scheduled · paused')).toBeVisible();
  expect(status).toHaveBeenCalledWith('other');
  await press('Cancel payment');
  expect(screen.getByText('Other supplier')).toBeVisible();
  expect(cancel).not.toHaveBeenCalled();
  await press('Confirm cancellation');
  expect(cancel.mock.calls).toEqual([[props.token, 'other']]);
  await press('Done');
  expect([...saved.values()]).toEqual([payment_id]);
  await screen.unmount();
  await render(<PaymentFlow {...props} />);
  expect(await screen.findByText('Pending approval')).toBeVisible();
  expect(status).toHaveBeenLastCalledWith(payment_id);
  expect(api.confirmPayment).toHaveBeenCalledTimes(1);
});

test('a creation replay after a lost save reloads the saved terms, not an empty draft', async () => {
  jest.mocked(api.saveDraft).mockRejectedValueOnce(new TypeError('lost response'));
  jest.spyOn(api, 'draftReceipt').mockRejectedValueOnce(new TypeError('offline'));
  const load = jest.spyOn(api, 'loadDraft').mockResolvedValue({
    draft_id: draftId, payment_id, payment_code, bill, expense_details: 'Supplies',
  });
  await review();
  await press('Check status');
  await press('Retry same request');
  expect(await screen.findByText('Saved draft')).toBeVisible();
  expect(load).toHaveBeenCalledWith(draftId);
  expect(jest.mocked(api.createDraft).mock.calls[1]).toEqual(jest.mocked(api.createDraft).mock.calls[0]);
  expect(screen.getByText('Supplies')).toBeVisible();
  expect(screen.queryByLabelText('Boleto code')).toBeNull();
  expect(screen.queryByText('Discard draft')).toBeNull();
  await press('Pay now');
  expect(await screen.findByText('Review payment')).toBeVisible();
  expect(api.saveDraft).toHaveBeenCalledTimes(1);
  expect(api.confirmPayment).not.toHaveBeenCalled();
});

test('a wrong code allows manual correction; Back invalidates that challenge instead of submitting again', async () => {
  jest.mocked(api.confirmPayment).mockRejectedValueOnce(new api.ApiError(400, 'INVALID_OTP', 'Incorrect code.'));
  const invalidate = jest.spyOn(api, 'invalidateCode').mockResolvedValue({
    payment_id, status: 'DRAFT', schedule_paused: false,
  });
  await review();
  await press('Continue to confirmation');
  await fireEvent.changeText(screen.getByLabelText('5-digit code'), '98765');
  await press('Confirm');
  expect(await screen.findByText(/Incorrect code/)).toBeVisible();
  expect(screen.getByLabelText('5-digit code')).toHaveDisplayValue('');
  await press('Use mock code');
  await press('Back');
  expect(invalidate).toHaveBeenCalledWith(props.token, challenge);
  expect(screen.queryByLabelText('5-digit code')).toBeNull();
  expect(api.confirmPayment).toHaveBeenCalledTimes(1);
});

test('expired authorization during quote blocks the flow before issuing a code', async () => {
  jest.mocked(api.quoteDraft).mockRejectedValueOnce(new api.ApiError(401));
  await review();
  await waitFor(() => expect(props.onAccessDenied).toHaveBeenCalledTimes(1));
  expect(screen.queryByText('Continue to confirmation')).toBeNull();
  expect(api.issueCode).not.toHaveBeenCalled();
});

test('a late storage read after leaving the workspace cannot start a new draft', async () => {
  const read = Promise.withResolvers<string | null>();
  jest.mocked(SecureStore.getItemAsync).mockReturnValueOnce(read.promise);
  await render(<PaymentFlow {...props} />);
  await waitFor(() => expect(SecureStore.getItemAsync).toHaveBeenCalled());
  await screen.unmount();
  await act(async () => { read.resolve(null); });
  expect(SecureStore.setItemAsync).not.toHaveBeenCalled();
  expect(api.createDraft).not.toHaveBeenCalled();
});
