import { fireEvent, render, screen } from '@testing-library/react-native';

import type { Challenge, Quote } from '../src/api';
import { PaymentReview } from '../src/PaymentReview';

const quote: Quote = {
  payment_id: 'payment-1', quote_id: 'quote-1', payee_name: 'Papelaria', payee_document: '12.345.678/0001-90',
  due_date: '2026-12-20', effective_due_date: '2026-12-21', requested_date: '2026-12-22',
  settlement_date: '2026-12-23', cutoff_rolled: true, is_scheduled: false,
  principal_centavos: '9007199254740993', fine_centavos: '1200', interest_centavos: '35',
  quote_centavos: '9007199254742228', days_late: 2, interest_days: 1,
};
const challenge: Challenge = {
  ...quote, amount_centavos: quote.quote_centavos, challenge_id: 'challenge-1', mock_code: '01234',
  expires_at_sp: '2026-12-22T22:04:30-03:00', approval_rule: 'none', approver_email: null,
  execution_enabled: true, schedule_enabled: true, schedule_paused: false,
};
const props = { quote, challenge, busy: false, onContinue: jest.fn(), onBack: jest.fn(), onConfirm: jest.fn() };

function button(name: string) {
  return screen.getByRole('button', { name });
}

test('reviews exact charges, grace and cutoff dates before requesting a code', async () => {
  const onConfirm = jest.fn();
  await render(<PaymentReview {...props} challenge={null} onConfirm={onConfirm} />);
  for (const value of [
    'Papelaria', 'CNPJ or CPF: 12.345.678/0001-90', '20/12/2026', '21/12/2026', '22/12/2026', '23/12/2026',
    'R$ 90.071.992.547.409,93', 'R$ 12,00', 'R$ 0,35', 'R$ 90.071.992.547.422,28', '2 days late · 1 day of interest',
  ]) expect(screen.getByText(value)).toBeVisible();
  expect(screen.getByText(/outside the provider’s payment window/)).toBeVisible();
  expect(screen.queryByLabelText('5-digit code')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Confirm' })).toBeNull();
  await fireEvent.press(button('Continue to confirmation'));
  expect(props.onContinue).toHaveBeenCalledTimes(1);
  expect(onConfirm).not.toHaveBeenCalled();
});

test('requires five digits and a separate press, including after filling a mock code', async () => {
  const onConfirm = jest.fn();
  await render(<PaymentReview {...props} onConfirm={onConfirm} />);
  expect(screen.getByText(/Confirm to pay now using simulated funds/)).toBeVisible();
  expect(screen.getByText(/Expires at 22:04:30/)).toBeVisible();
  expect(screen.getByText(/Three failed attempts lock this payment for 15 minutes/)).toBeVisible();
  const input = screen.getByLabelText('5-digit code');
  expect(input).toHaveDisplayValue('');
  for (const value of ['1234', 'abcde', '1234 ']) {
    await fireEvent.changeText(input, value);
    expect(button('Confirm')).toBeDisabled();
  }
  await fireEvent.changeText(input, '98765');
  await fireEvent(input, 'submitEditing');
  expect(button('Confirm')).toBeEnabled();
  await fireEvent.press(button('Use mock code'));
  expect(input).toHaveDisplayValue('01234');
  expect(onConfirm).not.toHaveBeenCalled();
  await fireEvent.press(button('Confirm'));
  expect(onConfirm).toHaveBeenCalledWith('01234');
  expect(input).toHaveDisplayValue('');
  expect(button('Confirm')).toBeDisabled();
});

test('disables actions while busy and never carries a filled code into a new challenge', async () => {
  await render(<PaymentReview {...props} />);
  await fireEvent.press(button('Use mock code'));
  await screen.rerender(<PaymentReview {...props} busy />);
  for (const name of ['Use mock code', 'Confirm', 'Back']) expect(button(name)).toBeDisabled();
  await screen.rerender(<PaymentReview {...props} challenge={{ ...challenge, challenge_id: 'challenge-2' }} />);
  expect(screen.getByLabelText('5-digit code')).toHaveDisplayValue('');
  expect(button('Confirm')).toBeDisabled();
  await fireEvent.press(button('Back'));
  expect(props.onBack).toHaveBeenCalledTimes(1);
});

test('distinguishes approval from immediate payment, including paused execution', async () => {
  await render(<PaymentReview {...props} challenge={{ ...challenge, approval_rule: 'one_approver', approver_email: 'ana@example.test' }} />);
  expect(screen.getByText(/ana@example.test. You cannot approve your own request/)).toBeVisible();
  expect(screen.getByText('Confirm to submit for approval. No money will be sent.')).toBeVisible();
  await screen.rerender(<PaymentReview {...props} challenge={{ ...challenge, execution_enabled: false }} />);
  expect(screen.getByText(/Confirm to authorize. Execution is paused; no money will be sent/)).toBeVisible();
});

test('explains scheduled approval, conditional noon retry and a paused schedule without promising settlement', async () => {
  const scheduled = { ...quote, is_scheduled: true, requested_date: '2026-12-26', settlement_date: '2026-12-28',
    due_date: '2026-12-29', effective_due_date: '2026-12-29', days_late: 0, interest_days: 0,
    fine_centavos: '0', interest_centavos: '0', quote_centavos: quote.principal_centavos };
  const terms: Challenge = { ...challenge, ...scheduled, amount_centavos: scheduled.quote_centavos,
    approval_rule: 'one_approver', approver_email: 'ana@example.test' };
  await render(<PaymentReview {...props} quote={scheduled} challenge={terms} />);
  expect(screen.getByText('Not needed for early payment')).toBeVisible();
  expect(screen.getByText(/26\/12\/2026 was a closed day/)).toBeVisible();
  const effect = screen.getByText(/request approval to schedule/);
  expect(effect).toHaveTextContent(/08:00 on 28\/12\/2026 \(São Paulo\)/);
  expect(effect).toHaveTextContent(/one retry at 12:00 that day only for a confirmed internal provider error and unchanged terms/);
  expect(effect).toHaveTextContent(/No funds will be reserved now\./);
  await screen.rerender(<PaymentReview {...props} quote={scheduled} challenge={{ ...terms, execution_enabled: false }} />);
  expect(screen.getByText(/submit a paused schedule for approval/)).toHaveTextContent(/neither the payment nor a 12:00 retry will run/);
  await screen.rerender(<PaymentReview {...props} quote={scheduled} challenge={{ ...terms, schedule_paused: true }} />);
  expect(screen.getByRole('alert')).toHaveTextContent(/Scheduling is paused/);
  expect(screen.queryByRole('button', { name: 'Confirm' })).toBeNull();
});
