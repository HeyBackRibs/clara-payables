import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { useLayoutEffect } from 'react';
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

async function open(content = <Workspace />) {
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  await render(<QueryClientProvider client={cache}>{content}</QueryClientProvider>);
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
