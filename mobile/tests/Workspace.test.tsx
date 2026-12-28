import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { AppState } from 'react-native';

import Workspace from '../app/index';
import * as api from '../src/api';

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

async function open() {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  await render(<QueryClientProvider client={cache}><Workspace /></QueryClientProvider>);
}

async function press(name: string) {
  const button = await screen.findByRole('button', { name });
  await fireEvent.press(button);
}

afterEach(() => { jest.restoreAllMocks(); });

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

test('resume revalidates the signed-in identity before showing any cached balance', async () => {
  jest.spyOn(api, 'getSession').mockResolvedValueOnce(signedIn).mockResolvedValue(guest);
  jest.spyOn(api, 'getDashboard').mockResolvedValue(overview);
  const event = jest.spyOn(AppState, 'addEventListener');
  await open();
  await press('Show amounts');
  const listeners = event.mock.calls.filter(([type]) => type === 'change');
  await act(async () => { for (const [, notify] of listeners) notify('background'); });
  expect(screen.getByText('Demo paused')).toBeVisible();
  expect(screen.queryByText(/R\$/)).toBeNull();
  await act(async () => { for (const [, notify] of listeners) notify('active'); });
  expect(await screen.findByRole('button', { name: 'Sign in' })).toBeDisabled();
  expect(screen.queryByText('Atlas Comércio')).toBeNull();
});
