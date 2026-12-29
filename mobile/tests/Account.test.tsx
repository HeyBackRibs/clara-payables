import { render, screen, userEvent } from '@testing-library/react-native';
import type * as ReactNative from 'react-native';

import { Account } from '../src/Account';
import type { AccountData, User } from '../src/api';

jest.mock('../src/DemoAction', () => {
  const { Text } = jest.requireActual<typeof ReactNative>('react-native');
  return { DemoAction: ({ action }: { action: string }) => <Text>{action === 'fund' ? 'Fund account' : 'Auto-ingest'}</Text> };
});

const user: User = {
  user_id: 'demo-002', email: 'approver@example.test', role: 'approver', company_name: 'Atlas Comércio',
};
const props = {
  token: 'token', onFunded: jest.fn(), onAccessDenied: jest.fn(),
  refreshing: false, onRefresh: jest.fn(), onLogout: jest.fn(),
};
const data: AccountData = {
  workspace_id: '0123456789abcdef0123456789abcdef',
  posted_balance_centavos: '20000', available_balance_centavos: '20000', active_holds_centavos: '0',
  entries: [
    { entry_id: 'e', entry_type: 'REVERSAL', payment_id: 'p1', amount_centavos: '9790', created_at_sp: '2026-12-24T23:45:01.123456-03:00' },
    { entry_id: 'd', entry_type: 'RELEASE', payment_id: 'p2', amount_centavos: '10210', created_at_sp: '2026-12-24T22:10:00-03:00' },
    { entry_id: 'c', entry_type: 'DEBIT', payment_id: 'p1', amount_centavos: '9790', created_at_sp: '2026-12-24T22:10:00-03:00' },
    { entry_id: 'b', entry_type: 'HOLD', payment_id: 'p2', amount_centavos: '10210', created_at_sp: '2026-12-24T21:04:00-03:00' },
    { entry_id: 'a', entry_type: 'FUNDING', payment_id: null, amount_centavos: '20000', created_at_sp: '2026-12-23T10:00:00-03:00' },
  ],
};

it('reveals and hides exact ledger amounts and balances together, including accessible labels', async () => {
  const events = userEvent.setup();
  const large = { ...data.entries[0], amount_centavos: '9007199254740993' };
  await render(<Account {...props} user={user} data={{ ...data, entries: [large] }} />);
  function expectMasked() {
    const money = /R\$|9007199254740993|90\.071\.992\.547\.409,93|20000|200,00/;
    expect(screen.queryByText(money, { includeHiddenElements: true })).toBeNull();
    expect(screen.queryByLabelText(money, { includeHiddenElements: true })).toBeNull();
    expect(screen.getAllByLabelText('Amount hidden')).toHaveLength(4);
  }
  expectMasked();
  await events.press(screen.getByRole('button', { name: 'Show amounts' }));
  expect(screen.getByText('R$ 90.071.992.547.409,93')).toBeVisible();
  expect(screen.getAllByText('R$ 200,00')).toHaveLength(2);
  expect(screen.getByText('R$ 0,00')).toBeVisible();
  await events.press(screen.getByRole('button', { name: 'Hide amounts' }));
  expectMasked();
});

it('preserves ledger order, São Paulo wall time and the distinction between holds and posted movements', async () => {
  await render(<Account {...props} user={user} data={data} />);
  expect(screen.getByText('São Paulo time')).toBeVisible();
  expect(screen.getByText('24/12/2026 · 23:45:01')).toBeVisible();
  const expected = ['Debit reversed', 'Hold released', 'Payment debited', 'Funds held', 'Account funded'];
  const kinds = screen.getAllByText(new RegExp(`^(${expected.join('|')})$`));
  expect(kinds).toHaveLength(expected.length);
  expected.forEach((kind, index) => expect(kinds[index]).toHaveTextContent(kind));
  expect(screen.getAllByText('Payment ID: p1')).toHaveLength(2);
  expect(screen.getAllByText('Payment ID: p2')).toHaveLength(2);
  expect(screen.getAllByText(/^Payment ID:/)).toHaveLength(4);
});

it.each(['operator', 'approver', 'admin'] as const)('shows empty history to %s and funding only to operators', async role => {
  await render(<Account {...props} user={{ ...user, role }} data={{ ...data, entries: [] }} />);
  expect(screen.getByText('No account transactions yet.')).toBeVisible();
  if (role === 'operator') expect(screen.getByText('Fund account')).toBeVisible();
  else expect(screen.queryByText('Fund account')).toBeNull();
});
