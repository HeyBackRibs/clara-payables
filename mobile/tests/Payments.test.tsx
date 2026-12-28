import { fireEvent, render, screen } from '@testing-library/react-native';
import { AppState, Platform } from 'react-native';

import type { PaymentResults, PaymentRow } from '../src/api';
import { Payments } from '../src/Payments';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-secure-store', () => ({ getItemAsync: async () => null }));

const initialState = AppState.currentState;
beforeEach(() => { AppState.currentState = 'active'; });
afterEach(() => { AppState.currentState = initialState; });

const payment: PaymentRow = {
  draft_id: null, requester_user_id: 'demo-001', designated_approver_id: 'demo-002', has_quote: true,
  payment_id: 'p-1', batch_id: 'weekly-1', payee_name: 'Papelaria', payee_document: '12.345.678/0001-90',
  status: 'RETRY_SCHEDULED', schedule_paused: true, is_scheduled: true, amount_centavos: '9007199254740993',
  source: 'manual', entry_channel: 'web', due_date: '2026-12-23', effective_settlement_date: '2026-12-24',
  rejection_code: null,
};
const data: PaymentResults = {
  workspace_id: 'a'.repeat(32), schedule_enabled: true,
  counts: { overview: 2, pending: 1, drafts: 0 },
  payments: [payment, { ...payment, payment_id: 'p-2', payee_name: null, status: 'PENDING_APPROVAL' }],
};
const props = {
  onOpen: jest.fn(),
  onApproval: jest.fn(),
  token: 'session', onIngested: jest.fn(), onAccessDenied: jest.fn(),
  user: { user_id: 'demo-003', email: 'admin@example.test', role: 'admin', company_name: 'Atlas Comércio' },
  refreshing: false, onRefresh: jest.fn(), onLogout: jest.fn(), filters: { tab: 'overview' }, data,
} as const;

async function press(name: string | RegExp) {
  const control = screen.getByRole('button', { name });
  await fireEvent.press(control);
}

const submitted = { ...payment, batch_id: null, status: 'PENDING_APPROVAL' };
const draft = {
  ...submitted, payment_id: 'p-2', payee_name: 'Livraria', status: 'DRAFT', draft_id: 'd-2', has_quote: false,
};
const operator = { ...props.user, role: 'operator', user_id: payment.requester_user_id } as const;

test('the requesting operator can start a payment, open a draft and view a quoted payment', async () => {
  const onOpen = jest.fn();
  const payments = [submitted, draft, { ...submitted, payment_id: 'p-3', payee_name: 'Mercado', has_quote: false }];
  await render(<Payments {...props} user={operator} data={{ ...data, payments }} onOpen={onOpen} onFilters={jest.fn()} />);
  await press('New payment');
  expect(onOpen.mock.calls[0][0].row).toBeNull();
  await press(/^Mercado,/);
  expect(screen.queryByRole('button', { name: /Open draft|View status/ })).toBeNull();
  await press(/^Livraria,/);
  await press('Open draft');
  expect(onOpen.mock.calls[1][0].row).toBe(draft);
  await press(/^Papelaria,/);
  await press('View status');
  expect(onOpen.mock.calls[2][0].row).toBe(submitted);
});

test.each([
  { reason: 'admin', user: { ...operator, role: 'admin' }, batch_id: null },
  { reason: 'approver', user: { ...operator, role: 'approver' }, batch_id: null },
  { reason: 'other requester', user: { ...operator, user_id: 'demo-002' }, batch_id: null },
  { reason: 'other operator’s batch', user: { ...operator, user_id: 'other' }, batch_id: 'weekly-1' },
] as const)('$reason cannot open drafts or submitted payments', async ({ user, batch_id }) => {
  const payments = [submitted, draft].map(row => ({ ...row, batch_id }));
  await render(<Payments {...props} user={user} data={{ ...data, payments }} onFilters={jest.fn()} />);
  await press(/^Papelaria,/);
  await press(/^Livraria,/);
  expect(screen.queryByRole('button', { name: /Open draft|View status/ })).toBeNull();
  expect(screen.queryByRole('button', { name: 'View batch' })).toBeNull();
  if (user.role !== 'operator') expect(screen.queryByRole('button', { name: /New payment|Auto-ingest/ })).toBeNull();
});

test('the requester opens an entire run instead of acting on an individual batch member', async () => {
  const onApproval = jest.fn();
  await render(<Payments {...props} user={operator} onApproval={onApproval} onFilters={jest.fn()} />);
  expect(await screen.findByRole('button', { name: 'Auto-ingest' })).toBeEnabled();
  await press(/^Papelaria,/);
  await press('View batch');
  expect(onApproval.mock.calls).toEqual([[{ kind: 'batch', id: 'weekly-1' }, data.workspace_id]]);
  expect(screen.queryByRole('button', { name: /Open draft|View status/ })).toBeNull();
});

test('an assigned approver reopens the parent batch, never a member, or the assigned single only', async () => {
  const user = { ...props.user, user_id: 'demo-002', role: 'approver' } as const;
  const payments = [
    { ...payment, status: 'PAID' },
    { ...submitted, payment_id: 'p-2', payee_name: 'Livraria' },
    { ...submitted, payment_id: 'p-3', payee_name: 'Mercado', designated_approver_id: 'backup' },
  ];
  const onApproval = jest.fn();
  await render(<Payments {...props} user={user} data={{ ...data, payments }} onApproval={onApproval} onFilters={jest.fn()} />);
  await press(/^Papelaria,/);
  await press('View batch');
  await press(/^Mercado,/);
  expect(screen.queryByText('View status')).toBeNull();
  await press(/^Livraria,/);
  await press('View status');
  expect(onApproval.mock.calls).toEqual([
    [{ kind: 'batch', id: 'weekly-1' }, data.workspace_id],
    [{ kind: 'payment', id: 'p-2' }, data.workspace_id],
  ]);
});

test.each(['Papelaria', '12.345.678/0001-90'])('submits %s explicitly and removes stale rows and counts', async q => {
  const onFilters = jest.fn();
  await render(<Payments {...props} onFilters={onFilters} />);
  expect(screen.getByRole('tab', { name: 'Pending: 1' })).toBeVisible();
  await fireEvent.changeText(screen.getByLabelText('Supplier or document'), ` ${q} `);
  expect(onFilters).not.toHaveBeenCalled();
  await press('Search');
  const filters = { tab: 'overview', q } as const;
  expect(onFilters).toHaveBeenCalledWith(filters);
  await screen.rerender(<Payments {...props} filters={filters} data={undefined} onFilters={onFilters} />);
  expect(screen.queryByText('Unnamed payee')).toBeNull();
  expect(screen.queryByRole('tab', { name: 'All: 2' })).toBeNull();
  expect(screen.queryByText('No matching payments.')).toBeNull();

  const matches = { ...data, counts: { overview: 1, pending: 0, drafts: 0 }, payments: [payment] };
  await screen.rerender(<Payments {...props} filters={filters} data={matches} onFilters={onFilters} />);
  expect(screen.getByRole('tab', { name: 'All: 1', selected: true })).toBeVisible();
  await fireEvent.press(screen.getByRole('tab', { name: 'Drafts: 0' }));
  expect(onFilters).toHaveBeenLastCalledWith({ tab: 'drafts', q });
  await screen.rerender(<Payments {...props} filters={{ tab: 'drafts', q }} data={{ ...matches, payments: [] }} onFilters={onFilters} />);
  expect(screen.getByText('No matching payments.')).toBeVisible();
  await press('Clear filters');
  expect(onFilters).toHaveBeenLastCalledWith({ tab: 'overview' });
  expect(screen.getByLabelText('Supplier or document')).toHaveDisplayValue('');
});

async function pick(label: string, timestamp: string) {
  await press(label);
  await fireEvent(screen.getByLabelText(`${label} picker`), 'valueChange', {}, new Date(timestamp));
  if (Platform.OS === 'ios') await press('Set date');
}

test('rejects reversed bounds and submits a single inclusive São Paulo day with status and search', async () => {
  const onFilters = jest.fn();
  await render(<Payments {...props} filters={{ tab: 'overview', q: 'Papelaria' }} onFilters={onFilters} />);
  await press('Filters');
  await press('Retry scheduled');
  await pick('Due from', '2026-12-24T03:00:00Z');
  await pick('Due to', '2026-12-24T02:59:59Z');
  expect(screen.getByRole('alert')).toHaveTextContent('Due from must be on or before Due to.');
  expect(screen.getByRole('button', { name: 'Apply filters' })).toBeDisabled();
  expect(onFilters).not.toHaveBeenCalled();
  await pick('Due to', '2026-12-25T02:59:59Z');
  await press('Apply filters');
  expect(onFilters).toHaveBeenCalledWith({
    tab: 'overview', q: 'Papelaria', status: 'RETRY_SCHEDULED', due_from: '2026-12-24', due_to: '2026-12-24',
  });
});

test('keeps amounts masked in expanded details, exposes only effective settlement, and reveals exact centavos', async () => {
  await render(<Payments {...props} onFilters={jest.fn()} />);
  expect(screen.getByText('Unnamed payee')).toBeVisible();
  await press(/^Papelaria, Due 23\/12\/2026, Retry scheduled · paused, Amount hidden$/);
  for (const detail of [
    'Document: 12.345.678/0001-90', 'Source: manual', 'Payment ID: p-1', 'Parent batch ID: weekly-1',
    'Channel: web', 'Timing: Scheduled', 'Effective settlement date: 24/12/2026',
  ]) expect(screen.getByText(detail)).toBeVisible();
  expect(screen.queryByText(/Requested/)).toBeNull();
  expect(screen.queryByText(/R\$|9007199254740993/, { includeHiddenElements: true })).toBeNull();
  expect(screen.queryByLabelText(/R\$|9007199254740993/, { includeHiddenElements: true })).toBeNull();
  await press('Show amounts');
  expect(screen.getAllByText('R$ 90.071.992.547.409,93')).toHaveLength(2);
  await press('Hide amounts');
  expect(screen.queryByLabelText(/R\$/)).toBeNull();
  expect(screen.queryByText(/R\$/)).toBeNull();
  await press(/^Papelaria,/);
  expect(screen.queryByText('Parent batch ID: weekly-1')).toBeNull();
});

test('refresh replaces expanded details with the current outcome, never a cached schedule or action', async () => {
  const onFilters = jest.fn();
  await render(<Payments {...props} onFilters={onFilters} />);
  await press(/^Papelaria,/);
  const rejected = {
    ...payment, status: 'REJECTED', rejection_code: 'WRONG_PAYEE', batch_id: null,
    is_scheduled: false, effective_settlement_date: null, entry_channel: 'mobile',
  } as const;
  const updated = { ...data, counts: { overview: 1, pending: 0, drafts: 0 }, payments: [rejected] };
  await screen.rerender(<Payments {...props} data={updated} onFilters={onFilters} />);
  expect(screen.getByText('Rejection code: WRONG_PAYEE')).toBeVisible();
  expect(screen.getByText('Channel: mobile')).toBeVisible();
  expect(screen.queryByText(/Parent batch ID|settlement date|Timing:/)).toBeNull();
  const reversed = { ...updated, payments: [{ ...rejected, status: 'REVERSED', rejection_code: null }] };
  await screen.rerender(<Payments {...props} data={reversed} onFilters={onFilters} />);
  expect(screen.getByText('Payment reversed.')).toBeVisible();
  expect(screen.queryByText(/Rejection code/)).toBeNull();
  expect(screen.queryByRole('button', { name: /^(Approve|Reject|Pay|Retry|Cancel)$/ })).toBeNull();
});
