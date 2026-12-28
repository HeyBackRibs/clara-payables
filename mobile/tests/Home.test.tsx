import { render, screen, userEvent } from '@testing-library/react-native';

import type { Dashboard, User } from '../src/api';
import { Home } from '../src/Home';

const user: User = {
  user_id: 'demo-002', email: 'approver@example.test', role: 'approver', company_name: 'Atlas Comércio',
};
const data: Dashboard = {
  account: {
    posted_balance_centavos: '20000', available_balance_centavos: '9790', active_holds_centavos: '10210',
  },
  payments: {
    counts: { overview: 4, pending: 2, drafts: 1 },
    sent_centavos: '10100',
    pending_centavos: '3500',
    payments: [
      { payment_id: 'a', payee_name: 'Papelaria', amount_centavos: '10100', due_date: '2026-12-23', status: 'SCHEDULED', schedule_paused: true },
      { payment_id: 'b', payee_name: null, amount_centavos: '4321', due_date: '2026-12-24', status: 'DRAFT' },
      { payment_id: 'c', payee_name: 'Embalagens', amount_centavos: '2500', due_date: '2026-12-25', status: 'PENDING_APPROVAL' },
      { payment_id: 'd', payee_name: 'Logística', amount_centavos: '1000', due_date: '2026-12-26', status: 'PENDING_APPROVAL' },
    ],
  },
};

it('keeps all balances, totals and individual amounts out of text and accessible labels until revealed', async () => {
  const events = userEvent.setup();
  await render(<Home user={user} data={data} refreshing={false} onRefresh={jest.fn()} onLogout={jest.fn()} />);
  expect(screen.queryByText(/R\$/, { includeHiddenElements: true })).toBeNull();
  expect(screen.queryByLabelText(/R\$/, { includeHiddenElements: true })).toBeNull();
  expect(screen.getAllByLabelText('Amount hidden')).toHaveLength(8);

  await events.press(screen.getByRole('button', { name: 'Show amounts' }));
  for (const value of ['200,00', '97,90', '102,10', '35,00', '43,21', '25,00']) {
    expect(screen.getByText(`R$ ${value}`)).toBeVisible();
  }
  expect(screen.getAllByText('R$ 101,00')).toHaveLength(2);
  expect(screen.queryByText('R$ 10,00')).toBeNull();

  await events.press(screen.getByRole('button', { name: 'Hide amounts' }));
  expect(screen.queryByText(/R\$/, { includeHiddenElements: true })).toBeNull();
  expect(screen.queryByLabelText(/R\$/, { includeHiddenElements: true })).toBeNull();
});

it('shows workspace counts and the first three payments by due date, including paused schedules', async () => {
  const events = userEvent.setup();
  const onRefresh = jest.fn();
  const onLogout = jest.fn();
  await render(<Home user={user} data={data} refreshing={false} onRefresh={onRefresh} onLogout={onLogout} />);
  expect(screen.getByText('Demo · Simulated funds')).toBeVisible();
  expect(screen.getByText('Atlas Comércio')).toBeVisible();
  expect(screen.getByText('Approver')).toBeVisible();
  for (const count of ['Total: 4', 'Pending: 2', 'Drafts: 1']) {
    expect(screen.getByLabelText(count)).toBeVisible();
  }
  expect(screen.getByText('Payments by due date')).toBeVisible();
  expect(screen.getByText('Papelaria')).toBeVisible();
  expect(screen.getByText('Scheduled · paused')).toBeVisible();
  expect(screen.getByText('Unnamed payee')).toBeVisible();
  expect(screen.getByText('Embalagens')).toBeVisible();
  expect(screen.getByText('Due 25/12/2026')).toBeVisible();
  expect(screen.queryByText('Logística')).toBeNull();
  await events.press(screen.getByRole('button', { name: 'Refresh' }));
  expect(onRefresh).toHaveBeenCalledTimes(1);
  await events.press(screen.getByRole('button', { name: 'Sign out' }));
  expect(onLogout).toHaveBeenCalledTimes(1);
});

it.each(['operator', 'approver', 'admin'] as const)('offers only read-only controls and sign out for %s', async role => {
  await render(<Home user={{ ...user, role }} data={data} refreshing={false} onRefresh={jest.fn()} onLogout={jest.fn()} />);
  expect(screen.getAllByRole('button')).toHaveLength(3);
  for (const name of ['Sign out', 'Refresh', 'Show amounts']) {
    expect(screen.getByRole('button', { name })).toBeEnabled();
  }
});

it('distinguishes an empty workspace from a refresh in progress', async () => {
  const empty = {
    ...data,
    payments: { counts: { overview: 0, pending: 0, drafts: 0 }, payments: [], sent_centavos: '0', pending_centavos: '0' },
  };
  await render(<Home user={user} data={empty} refreshing onRefresh={jest.fn()} onLogout={jest.fn()} />);
  expect(screen.getByText('No payments yet.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Refresh' })).toBeDisabled();
});
