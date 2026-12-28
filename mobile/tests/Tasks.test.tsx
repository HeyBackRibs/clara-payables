import { render, screen, userEvent } from '@testing-library/react-native';

import type { Inbox, User } from '../src/api';
import { Tasks } from '../src/Tasks';

const user: User = {
  user_id: 'demo-002', email: 'approver@example.test', role: 'approver', company_name: 'Atlas Comércio',
};
const request = { requester_email: 'operator@example.test', effective_settlement_date: '2026-12-24' };
const data: Inbox = {
  workspace_id: '0123456789abcdef0123456789abcdef',
  signer_user_id: user.user_id, signer_email: user.email,
  approvals: [
    { ...request, kind: 'batch', id: 'b1', item_count: 2, total_centavos: '9007199254740993' },
    { ...request, kind: 'payment', id: 'p1', item_count: 1, total_centavos: '9790' },
  ],
};
const props = { user, data, refreshing: false, recovery: null, onOpen: jest.fn(), onLogout: jest.fn(), onRefresh: jest.fn() };

it('masks totals in the list and spoken labels, then reveals exact amounts together', async () => {
  const events = userEvent.setup();
  await render(<Tasks {...props} />);
  function expectMasked() {
    const money = /R\$|9007199254740993|9790|409,93|97,90/;
    expect(screen.queryByText(money, { includeHiddenElements: true })).toBeNull();
    expect(screen.queryByLabelText(money, { includeHiddenElements: true })).toBeNull();
    expect(screen.getAllByRole('button', { name: /Amount hidden/ })).toHaveLength(2);
  }
  expectMasked();
  await events.press(screen.getByRole('button', { name: 'Show amounts' }));
  expect(screen.getByText('R$ 90.071.992.547.409,93')).toBeVisible();
  expect(screen.getByText('R$ 97,90')).toBeVisible();
  expect(screen.getByRole('button', {
    name: 'Batch · 2 boletos, Batch ID: b1, Requested by operator@example.test, Effective date: 24/12/2026, R$ 90.071.992.547.409,93',
  })).toBeVisible();
  expect(screen.getByRole('button', { name: /^Payment · 1 boleto, .*R\$ 97,90$/ })).toBeVisible();
  await events.press(screen.getByRole('button', { name: 'Hide amounts' }));
  expectMasked();
});

it.each(['payment', 'batch'] as const)('distinguishes identical %s tasks by their full visible and spoken IDs', async kind => {
  const events = userEvent.setup();
  const onOpen = jest.fn();
  const ids = ['0123456789abcdef0123456789abcde1', '0123456789abcdef0123456789abcde2'];
  const approvals = ids.map(id => ({ ...request, kind, id, item_count: 1, total_centavos: '9790' }));
  await render(<Tasks {...props} data={{ ...data, approvals }} onOpen={onOpen} />);
  for (const id of ids) {
    const reference = `${kind === 'batch' ? 'Batch' : 'Payment'} ID: ${id}`;
    expect(screen.getByText(reference)).toBeVisible();
    await events.press(screen.getByRole('button', { name: new RegExp(reference) }));
    expect(onOpen).toHaveBeenLastCalledWith({ kind, id });
  }
});

it('opens each assigned request independently of a saved decision, even after it leaves the list', async () => {
  const events = userEvent.setup();
  const recovery = { kind: 'batch', id: 'previous' } as const;
  const onOpen = jest.fn();
  await render(<Tasks {...props} recovery={recovery} onOpen={onOpen} />);
  await events.press(screen.getByRole('button', { name: /^Batch/ }));
  await events.press(screen.getByRole('button', { name: /^Payment/ }));
  await events.press(screen.getByRole('button', { name: 'Recover decision' }));
  expect(onOpen.mock.calls).toEqual([[{ kind: 'batch', id: 'b1' }], [{ kind: 'payment', id: 'p1' }], [recovery]]);
});

it('withholds stale tasks and disables recovery while refreshing instead of reporting an empty inbox', async () => {
  const events = userEvent.setup();
  const recovery = { kind: 'payment', id: 'previous' } as const;
  await render(<Tasks {...props} data={{ ...data, approvals: [] }} />);
  expect(screen.getByText('No pending tasks.')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Recover decision' })).toBeNull();
  await events.press(screen.getByRole('button', { name: 'Refresh' }));
  expect(props.onRefresh).toHaveBeenCalledTimes(1);
  await screen.rerender(<Tasks {...props} refreshing recovery={recovery} />);
  expect(screen.getByText('Updating tasks…')).toBeVisible();
  expect(screen.queryByText('No pending tasks.')).toBeNull();
  expect(screen.queryByRole('button', { name: /^(Batch|Payment)/ })).toBeNull();
  expect(screen.getByRole('button', { name: 'Recover decision' })).toBeDisabled();
});
