import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { randomUUID } from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import { AppState } from 'react-native';

import * as api from '../src/api';
import { DemoAction } from '../src/DemoAction';
import { pendingKey } from '../src/pending';

jest.mock('expo-crypto', () => ({ randomUUID: jest.fn() }));
jest.mock('expo-secure-store', () => ({ getItemAsync: jest.fn(), setItemAsync: jest.fn(), deleteItemAsync: jest.fn() }));

const id = 'c969859a-110f-4c5d-9ce0-831c87cf1185';
const props = {
  action: 'fund',
  user: { user_id: 'demo-001', role: 'operator', email: 'operator@clara.test', company_name: 'Atlas Comércio' },
  workspaceId: 'a'.repeat(32), token: 'signed-in', refreshing: false, onApplied: jest.fn(), onAccessDenied: jest.fn(),
} as const;
const initialState = AppState.currentState;
const saved = new Map<string, string>();

beforeEach(() => {
  AppState.currentState = 'active';
  saved.clear();
  jest.clearAllMocks();
  jest.mocked(randomUUID).mockReturnValue(id);
  jest.mocked(SecureStore.getItemAsync).mockImplementation(async key => saved.get(key) ?? null);
  jest.mocked(SecureStore.setItemAsync).mockImplementation(async (key, value) => { saved.set(key, value); });
  jest.mocked(SecureStore.deleteItemAsync).mockImplementation(async key => { saved.delete(key); });
});

afterEach(() => {
  AppState.currentState = initialState;
  jest.restoreAllMocks();
});

async function press(name: string) {
  await fireEvent.press(await screen.findByRole('button', { name }));
}

test('auto-ingest persists before sending and recovers a lost response without creating more drafts', async () => {
  const key = pendingKey('ingest', props.workspaceId, props.user.user_id);
  let savedAtSend: string | undefined;
  const ingest = jest.spyOn(api, 'ingestBills').mockImplementation(async () => {
    savedAtSend = saved.get(key);
    throw new Error('lost response');
  });
  const receipt = jest.spyOn(api, 'getIngestReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} action="ingest" />);
  await press('Auto-ingest');
  expect(await screen.findByText('Drafts added. Nothing submitted.')).toBeVisible();
  expect(savedAtSend).toBe(id);
  expect(ingest.mock.calls).toEqual([[props.token, id]]);
  expect(receipt.mock.calls).toEqual([[id]]);
  expect(props.onApplied).toHaveBeenCalledTimes(1);
  expect(saved.get(key)).toBe(id);
  expect(screen.queryByText('Auto-ingest')).toBeNull();
});

test('saved ingest waits for Done before another request and never clears pending funding', async () => {
  const fundKey = pendingKey('fund', props.workspaceId, props.user.user_id);
  const ingestKey = pendingKey('ingest', props.workspaceId, props.user.user_id);
  const previous = 'ced22db8-02fb-42d8-aaf8-d7f1398d9505';
  const credit = '07e29d2b-896b-4fc0-a5b2-d283d1a93888';
  saved.set(fundKey, credit);
  saved.set(ingestKey, previous);
  const ingest = jest.spyOn(api, 'ingestBills').mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getIngestReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} action="ingest" />);
  expect(await screen.findByText('Drafts added. Nothing submitted.')).toBeVisible();
  expect(receipt.mock.calls).toEqual([[previous]]);
  expect(ingest).not.toHaveBeenCalled();
  expect(screen.queryByText('Auto-ingest')).toBeNull();
  expect(saved.get(ingestKey)).toBe(previous);
  await press('Done');
  expect(await screen.findByText('Auto-ingest')).toBeVisible();
  expect(saved.has(ingestKey)).toBe(false);
  await press('Auto-ingest');
  expect(ingest.mock.calls).toEqual([[props.token, id]]);
  expect(saved.get(ingestKey)).toBe(id);
  expect(saved.get(fundKey)).toBe(credit);
});

test('a lost response reads the original receipt and announces the credit without an amount', async () => {
  let savedAtSend: string[] = [];
  const fund = jest.spyOn(api, 'fundAccount').mockImplementation(async () => {
    savedAtSend = [...saved.values()];
    throw new Error('lost response');
  });
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  expect(await screen.findByRole('alert')).toHaveTextContent(/^Account funded\.$/);
  expect(fund).toHaveBeenCalledTimes(1);
  expect(savedAtSend).toEqual([id]);
  expect(fund).toHaveBeenCalledWith(props.token, id);
  expect(receipt).toHaveBeenCalledWith(id);
  expect([...saved.values()]).toEqual([id]);
  expect(screen.queryByText('Fund account')).toBeNull();
  expect(props.onApplied).toHaveBeenCalledTimes(1);
  await press('Done');
  expect(await screen.findByText('Fund account')).toBeVisible();
  expect(saved.size).toBe(0);
});

test('404, reload and offline status checks never replay; explicit retry sends the same key', async () => {
  const fund = jest.spyOn(api, 'fundAccount').mockRejectedValueOnce(new Error('timeout')).mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockRejectedValueOnce(new api.ApiError(404))
    .mockRejectedValue(new Error('offline'));
  await render(<DemoAction {...props} />);
  await press('Fund account');
  expect(await screen.findByText(/Status unknown/)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Fund account' })).toBeNull();
  expect([...saved.values()]).toEqual([id]);
  const [key] = saved.keys();
  expect(key).toMatch(/^[a-zA-Z0-9_.-]+$/);
  expect(key).not.toContain(props.token);
  await screen.unmount();
  await render(<DemoAction {...props} token="renewed" />);
  await press('Check status');
  expect(await screen.findByText(/Status unknown/)).toBeVisible();
  expect(receipt.mock.calls).toEqual([[id], [id], [id]]);
  expect(props.onApplied).not.toHaveBeenCalled();
  expect(fund).toHaveBeenCalledTimes(1);
  await press('Retry same request');
  expect(await screen.findByText('Account funded.')).toBeVisible();
  expect(fund.mock.calls).toEqual([[props.token, id], ['renewed', id]]);
  expect(randomUUID).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual([id]);
  expect(screen.queryByText('Fund account')).toBeNull();
});

test('a second press and a returning screen cannot start another write while the first is pending', async () => {
  const write = Promise.withResolvers<void>();
  const fund = jest.spyOn(api, 'fundAccount').mockReturnValue(write.promise);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  await press('Funding account…');
  expect(fund).toHaveBeenCalledTimes(1);
  await screen.unmount();
  await render(<DemoAction {...props} />);
  expect(screen.queryByRole('button')).toBeNull();
  expect(receipt).not.toHaveBeenCalled();
  await act(async () => { write.resolve(); });
  expect(await screen.findByText('Account funded.')).toBeVisible();
  expect(receipt).toHaveBeenCalledWith(id);
  expect(fund).toHaveBeenCalledTimes(1);
  expect(props.onApplied).toHaveBeenCalledTimes(1);
});

test('leaving during persistence cannot send, and only this actor in this workspace can recover', async () => {
  const storage = Promise.withResolvers<void>();
  jest.mocked(SecureStore.setItemAsync).mockImplementationOnce(async (key, value) => {
    await storage.promise;
    saved.set(key, value);
  });
  const fund = jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<DemoAction {...props} />);
  await press('Fund account');
  await screen.unmount();
  await render(<DemoAction {...props} user={{ ...props.user, user_id: 'demo-002' }} />);
  await act(async () => { storage.resolve(); });
  expect(await screen.findByText('Fund account')).toBeVisible();
  await screen.rerender(<DemoAction {...props} workspaceId={'b'.repeat(32)} />);
  expect(await screen.findByText('Fund account')).toBeVisible();
  expect(receipt).not.toHaveBeenCalled();
  await screen.rerender(<DemoAction {...props} />);
  expect(await screen.findByText(/Status unknown/)).toBeVisible();
  expect(receipt).toHaveBeenCalledWith(id);
  expect(fund).not.toHaveBeenCalled();
});

test('returning before Done recovers by receipt and waits for an acknowledged deletion across unmount', async () => {
  const deletion = Promise.withResolvers<void>();
  jest.mocked(SecureStore.deleteItemAsync).mockImplementationOnce(async key => {
    await deletion.promise;
    saved.delete(key);
  });
  const fund = jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  expect(await screen.findByText('Account funded.')).toBeVisible();
  expect(screen.queryByText('Fund account')).toBeNull();
  expect(SecureStore.deleteItemAsync).not.toHaveBeenCalled();
  await screen.unmount();
  await render(<DemoAction {...props} />);
  expect(await screen.findByText('Account funded.')).toBeVisible();
  expect(receipt).toHaveBeenCalledWith(id);
  expect([...saved.values()]).toEqual([id]);
  await press('Done');
  expect(SecureStore.deleteItemAsync).toHaveBeenCalledTimes(1);
  await screen.unmount();
  await render(<DemoAction {...props} />);
  expect(screen.queryByRole('button')).toBeNull();
  await act(async () => { deletion.resolve(); });
  expect(await screen.findByText('Fund account')).toBeVisible();
  expect(saved.size).toBe(0);
  expect(receipt).toHaveBeenCalledTimes(1);
  expect(fund).toHaveBeenCalledTimes(1);
  expect(randomUUID).toHaveBeenCalledTimes(1);
});

test('failed acknowledgment offers only a cleanup retry, not a second credit', async () => {
  jest.mocked(SecureStore.deleteItemAsync).mockRejectedValueOnce(new Error('locked'));
  const fund = jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  await press('Done');
  expect(await screen.findByText(/Could not clear/)).toBeVisible();
  expect(screen.queryByText('Fund account')).toBeNull();
  expect([...saved.values()]).toEqual([id]);
  await press('Try again');
  expect(await screen.findByText('Fund account')).toBeVisible();
  expect(receipt).not.toHaveBeenCalled();
  expect(fund).toHaveBeenCalledTimes(1);
  expect(props.onApplied).toHaveBeenCalledTimes(1);
  expect(saved.size).toBe(0);
});

test.each([401, 403])('POST %i blocks funding without a receipt lookup, even across a tab switch', async status => {
  const write = Promise.withResolvers<void>();
  const fund = jest.spyOn(api, 'fundAccount').mockReturnValue(write.promise);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockResolvedValue(undefined);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  await screen.unmount();
  await render(<DemoAction {...props} />);
  await act(async () => { write.reject(new api.ApiError(status)); });
  expect(props.onAccessDenied).toHaveBeenCalledTimes(1);
  expect(props.onApplied).not.toHaveBeenCalled();
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.queryByText(/Status unknown/)).toBeNull();
  expect(receipt).not.toHaveBeenCalled();
  expect(fund).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual([id]);
});

test.each([401, 403])('receipt %i blocks funding without a retry', async status => {
  const fund = jest.spyOn(api, 'fundAccount').mockRejectedValue(new Error('lost response'));
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockRejectedValue(new api.ApiError(status));
  await render(<DemoAction {...props} />);
  await press('Fund account');
  expect(props.onAccessDenied).toHaveBeenCalledTimes(1);
  expect(props.onApplied).not.toHaveBeenCalled();
  expect(screen.queryByRole('button')).toBeNull();
  expect(screen.queryByText(/Status unknown/)).toBeNull();
  expect(receipt).toHaveBeenCalledTimes(1);
  expect(fund).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual([id]);
});

test('a receipt verified after leaving notifies the workspace without discarding the request', async () => {
  const read = Promise.withResolvers<void>();
  jest.spyOn(api, 'fundAccount').mockRejectedValue(new Error('lost response'));
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockReturnValue(read.promise);
  await render(<DemoAction {...props} />);
  await press('Fund account');
  expect(receipt).toHaveBeenCalledWith(id);
  await screen.unmount();
  await act(async () => { read.resolve(); });
  expect(props.onApplied).toHaveBeenCalledTimes(1);
  expect([...saved.values()]).toEqual([id]);
  expect(SecureStore.deleteItemAsync).not.toHaveBeenCalled();
});

test('storage errors block sends; retry reads back a write that may have succeeded', async () => {
  jest.mocked(SecureStore.getItemAsync).mockRejectedValueOnce(new Error('locked'));
  jest.mocked(SecureStore.setItemAsync).mockImplementationOnce(async (key, value) => {
    saved.set(key, value);
    throw new Error('interrupted');
  });
  const fund = jest.spyOn(api, 'fundAccount').mockResolvedValue(undefined);
  const receipt = jest.spyOn(api, 'getFundingReceipt').mockRejectedValue(new api.ApiError(404));
  await render(<DemoAction {...props} />);
  expect(await screen.findByText(/Funding paused/)).toBeVisible();
  await press('Try again');
  await press('Fund account');
  expect(await screen.findByText(/Funding paused/)).toBeVisible();
  await press('Try again');
  expect(await screen.findByText(/Status unknown/)).toBeVisible();
  expect(receipt).toHaveBeenCalledWith(id);
  expect([...saved.values()]).toEqual([id]);
  expect(fund).not.toHaveBeenCalled();
});
