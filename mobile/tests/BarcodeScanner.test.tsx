import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { AppState } from 'react-native';

import { BarcodeScanner } from '../src/BarcodeScanner';

jest.mock('expo-camera', () => ({ CameraView: jest.requireActual('react-native').View }));

const line = '00090000010000000000000000000018616670000010001';
const frame = { type: 'itf14', data: '00096166700000100010000000000000000000000001' };
const initialState = AppState.currentState;
beforeEach(() => { AppState.currentState = 'active'; });
afterEach(() => {
  AppState.currentState = initialState;
  jest.restoreAllMocks();
});

async function open() {
  const onRead = jest.fn();
  const onClose = jest.fn();
  const { unmount } = await render(<BarcodeScanner onRead={onRead} onClose={onClose} />);
  const camera = screen.getByTestId('boleto-camera');
  // Keep the original callback to simulate frames already queued by native code.
  const scan = camera.props.onBarcodeScanned as (event: typeof frame) => void;
  return { camera, scan, onRead, onClose, unmount };
}

test('only a valid ITF boleto reaches lookup, once even for simultaneous frames', async () => {
  const { camera, scan, onRead, onClose } = await open();
  expect(screen.getByRole('header', { name: 'Scan boleto' })).toBeVisible();
  expect(camera.props.facing).toBe('back');
  expect(camera.props.barcodeScannerSettings).toEqual({ barcodeTypes: ['itf14'] });
  for (const invalid of [
    { ...frame, type: 'qr' }, { ...frame, data: null }, { ...frame, data: line },
    { ...frame, data: frame.data.slice(0, -1) + '2' },
  ]) {
    await fireEvent(camera, 'barcodeScanned', invalid);
    expect(screen.getByRole('alert')).toHaveTextContent(/Invalid boleto/);
    expect(onRead).not.toHaveBeenCalled();
  }
  await act(() => { scan(frame); scan(frame); });
  expect(onRead).toHaveBeenCalledTimes(1);
  expect(onRead).toHaveBeenCalledWith(line);
  expect(onClose).not.toHaveBeenCalled();
});

test('camera failure stops scanning but keeps manual entry available', async () => {
  const { camera, scan, onRead, onClose } = await open();
  await fireEvent(camera, 'mountError', { message: 'native diagnostics' });
  expect(screen.getByRole('alert')).toHaveTextContent(/Camera unavailable/);
  expect(screen.queryByTestId('boleto-camera')).toBeNull();
  await act(() => scan(frame));
  expect(onRead).not.toHaveBeenCalled();
  await fireEvent.press(screen.getByRole('button', { name: 'Enter manually' }));
  expect(onClose).toHaveBeenCalledTimes(1);
});

test('manual entry cancels queued reads before the modal unmounts', async () => {
  const { scan, onRead, onClose } = await open();
  await fireEvent.press(screen.getByRole('button', { name: 'Enter manually' }));
  await act(() => scan(frame));
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(onRead).not.toHaveBeenCalled();
});

test('backgrounding cancels the scan even after the app becomes active again', async () => {
  const events = jest.spyOn(AppState, 'addEventListener');
  const { scan, onRead, onClose } = await open();
  await act(() => {
    for (const [type, notify] of events.mock.calls) {
      if (type === 'change') { notify('background'); notify('active'); }
    }
    scan(frame);
  });
  expect(onClose).toHaveBeenCalledTimes(1);
  expect(onRead).not.toHaveBeenCalled();
});

test('a queued frame cannot submit after the parent removes the scanner', async () => {
  const { scan, onRead, unmount } = await open();
  await unmount();
  await act(() => scan(frame));
  expect(onRead).not.toHaveBeenCalled();
});
