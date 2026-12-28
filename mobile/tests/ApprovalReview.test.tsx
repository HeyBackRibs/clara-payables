import { fireEvent, render, screen } from '@testing-library/react-native';

import type { ApprovalDetail, ApprovalItem } from '../src/api';
import { ApprovalReview } from '../src/ApprovalReview';

const item: ApprovalItem = {
  id: 'paper', payee_name: 'Papelaria', payee_document: '12.345.678/0001-90', due_date: '2026-12-15',
  principal_centavos: '10001', fine_centavos: '200', interest_centavos: '9', amount_centavos: '10210',
  status: 'PENDING_APPROVAL', rejection_code: null, effective_due_date: null,
};
const second = { ...item, id: 'box', payee_name: 'Embalagens', payee_document: '111.222.333-44',
  principal_centavos: '9790', fine_centavos: '0', interest_centavos: '0', amount_centavos: '9790' };
const batch: ApprovalDetail = {
  viewer_user_id: 'signer-1', viewer_email: 'ana@example.test', viewer_role: 'approver',
  kind: 'batch', id: 'batch-1', requester_email: 'operator@example.test', approver_email: 'ana@example.test',
  requested_date: '2026-12-20', effective_settlement_date: '2026-12-21', total_centavos: '20000', paid_centavos: null,
  status: 'PENDING_APPROVAL', execution_enabled: true, schedule_enabled: true, schedule_paused: false,
  is_scheduled: false, locked: false, invalidated: false, quote_id: null,
  items: [{ ...item, due_date: '2026-12-13', effective_due_date: '2026-12-14' },
    { ...second, effective_due_date: second.due_date }],
};
const single: ApprovalDetail = { ...batch, kind: 'payment', id: 'paper', quote_id: 'quote',
  total_centavos: '10210', items: [item] };
const props = { busy: false, error: null, onApprove: jest.fn(), onReject: jest.fn(), onCheck: jest.fn() };

function button(name: string) {
  return screen.getByRole('button', { name });
}

test('shows submitted terms and only one decision for the entire batch', async () => {
  await render(<ApprovalReview {...props} detail={batch} />);
  for (const value of ['Batch ID: batch-1', 'Bill ID: paper', 'Bill ID: box', '13/12/2026', 'Provider-adjusted due date', '14/12/2026',
    'operator@example.test', 'ana@example.test', '20/12/2026', '21/12/2026', 'R$ 200,00',
    'Papelaria', 'CNPJ or CPF: 12.345.678/0001-90', 'R$ 100,01', 'R$ 2,00', 'R$ 0,09', 'R$ 102,10', 'Embalagens']) {
    expect(screen.getByText(value)).toBeVisible();
  }
  expect(screen.getByText(/next business day in São Paulo/)).toBeVisible();
  await fireEvent.press(button('Approve batch'));
  expect(props.onApprove).toHaveBeenCalledTimes(1);
  await screen.rerender(<ApprovalReview {...props} detail={batch} busy />);
  for (const name of ['Approve batch', 'Reject', 'Check status']) expect(button(name)).toBeDisabled();
});

test('keeps paid and refused items visible after partial settlement, with no repeat decision', async () => {
  const detail = { ...batch, status: 'PARTIALLY_SETTLED', paid_centavos: '9790', items: [
    { ...item, status: 'FAILED', rejection_code: 'ALREADY_PAID_ELSEWHERE' }, { ...second, status: 'PAID' },
  ] };
  const onCheck = jest.fn();
  await render(<ApprovalReview {...props} detail={detail} onCheck={onCheck} />);
  for (const value of ['Partially settled', '2 boletos · Approved total', 'R$ 200,00', 'Paid before reversals: R$ 97,90',
    'Batch ID: batch-1', 'Bill ID: paper', 'Bill ID: box', 'Papelaria', 'Failed', 'Reason: Already paid elsewhere', 'Embalagens', 'Paid']) {
    expect(screen.getByText(value)).toBeVisible();
  }
  expect(screen.queryByRole('button', { name: /Approve|Reject/ })).toBeNull();
  await fireEvent.press(button('Check status'));
  expect(onCheck).toHaveBeenCalledTimes(1);
});

test('a released retry is not described as an outstanding hold', async () => {
  const detail = { ...batch, status: 'PROCESSING', is_scheduled: true, paid_centavos: '9790',
    items: [{ ...item, status: 'RETRY_SCHEDULED' }, { ...second, status: 'PAID' }] };
  await render(<ApprovalReview {...props} detail={detail} />);
  expect(screen.getByText(/12:00 São Paulo time/)).toHaveTextContent(/holds were released/);
  expect(screen.queryByText(/remain on hold/)).toBeNull();
  await screen.rerender(<ApprovalReview {...props} detail={{ ...detail, schedule_paused: true }} />);
  expect(screen.getByText(/Retries are paused/)).toBeVisible();
});

test.each([
  { ...batch, locked: true }, { ...batch, invalidated: true }, { ...batch, execution_enabled: false },
  { ...single, quote_id: null, items: [{ ...item, fine_centavos: null, interest_centavos: null }] },
  { ...single, is_scheduled: true, schedule_enabled: false }, { ...single, is_scheduled: true, schedule_paused: true },
])('allows rejection but not approval when blocked (case %#)', async detail => {
  const onReject = jest.fn();
  await render(<ApprovalReview {...props} detail={detail} onReject={onReject} />);
  expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull();
  await fireEvent.press(button('Reject'));
  expect(onReject).toHaveBeenCalledTimes(1);
});

test('distinguishes an immediate payment, a future release and an approval without execution', async () => {
  await render(<ApprovalReview {...props} detail={single} />);
  expect(screen.getByText('Payment ID: paper')).toBeVisible();
  expect(screen.queryByText(/^Bill ID:|Provider-adjusted due date/)).toBeNull();
  expect(button('Approve and Pay')).toBeEnabled();
  const scheduled = { ...single, is_scheduled: true };
  await screen.rerender(<ApprovalReview {...props} detail={scheduled} />);
  expect(button('Approve schedule')).toBeEnabled();
  expect(screen.getByText(/08:00 São Paulo time/)).toHaveTextContent(/No funds are reserved now/);
  const paused = { ...scheduled, execution_enabled: false, schedule_paused: true };
  await screen.rerender(<ApprovalReview {...props} detail={paused} />);
  expect(button('Approve only, no payment')).toBeEnabled();
  expect(screen.getByText(/will not reserve funds or run the scheduled payment/)).toBeVisible();
  await screen.rerender(<ApprovalReview {...props} detail={{ ...paused, status: 'SCHEDULED',
    items: [{ ...item, status: 'SCHEDULED' }] }} />);
  expect(screen.getByText('Payment ID: paper')).toBeVisible();
  expect(screen.getByText('Scheduled · paused')).toBeVisible();
  expect(screen.getByText(/This schedule will not run/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /Approve|Reject/ })).toBeNull();
});
