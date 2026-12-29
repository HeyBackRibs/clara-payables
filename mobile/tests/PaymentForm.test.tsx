import { act, fireEvent, render, screen } from '@testing-library/react-native';
import { Camera, type PermissionResponse } from 'expo-camera';
import { getDocumentAsync } from 'expo-document-picker';
import { Platform } from 'react-native';

import { PaymentForm } from '../src/PaymentForm';

jest.mock('@react-native-community/datetimepicker', () => jest.requireActual('react-native').View);
jest.mock('expo-camera', () => ({
  Camera: { requestCameraPermissionsAsync: jest.fn() },
  CameraView: jest.requireActual('react-native').View,
}));
jest.mock('expo-document-picker', () => ({ getDocumentAsync: jest.fn() }));
const mockOpen = jest.fn();
jest.mock('expo-file-system', () => ({ File: class { open = mockOpen; }, FileMode: { ReadOnly: 'r' } }));

const variable = '00190000330000000000000000000000900000000000000';
const code = '00090000010000000000000000000018616670000010001';
const bill = { payee_name: 'Papelaria', payee_document: '12.345.678/0001-90', due_date: '2026-12-21', amount_centavos: '10001' };
const known = { payment_code: code, source: 'typed', bill };
const demo = {
  payment_code: code, source: 'typed', bill: null, encoded_amount_centavos: '10001',
  demo: { payee_name: bill.payee_name, payee_document: bill.payee_document, due_date: bill.due_date,
    settlement_date: '2026-12-18', expense_details: 'Supplies' },
};
const draftId = 'a'.repeat(32);
const failed = jest.fn();
const props = {
  onPicking: jest.fn(), visible: true,
  draftId, token: 'operator', saved: null, scheduleEnabled: true, busy: false,
  run: (work: () => Promise<void>) => { void work().catch(failed); }, onSave: jest.fn(), onCancel: jest.fn(),
};
const asset = { name: 'bill.XML', uri: 'file:///bill.XML', lastModified: 1, size: 3 };

function json(value: unknown) {
  return new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } });
}

async function press(name: string) {
  await fireEvent.press(screen.getByRole('button', { name }));
}

async function toggleSchedule() {
  await fireEvent.press(screen.getByRole('checkbox', { name: 'Schedule for later' }));
}

async function enter(label: string, value: string) {
  await fireEvent.changeText(screen.getByLabelText(label), value);
}

async function pick(label: string) {
  await press(label);
  await fireEvent(screen.getByLabelText(`${label} picker`), 'valueChange', {}, new Date('2026-12-25T02:59:59Z'));
  if (Platform.OS === 'ios') await press('Set date');
}

afterEach(() => {
  jest.mocked(getDocumentAsync).mockReset();
  jest.mocked(Camera.requestCameraPermissionsAsync).mockReset();
  jest.restoreAllMocks();
  jest.clearAllMocks();
});

test.each(['denied', 'unavailable'])('camera %s leaves the original entry editable; only a valid line reaches lookup', async reason => {
  const permission = jest.mocked(Camera.requestCameraPermissionsAsync);
  if (reason === 'denied') permission.mockResolvedValueOnce({ granted: false } as PermissionResponse);
  else permission.mockRejectedValueOnce(new Error('No camera'));
  const request = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(known));
  await render(<PaymentForm {...props} />);
  await toggleSchedule();
  await pick('Requested date (São Paulo)');
  const barcode = '00096166700000100010000000000000000000000001';
  const invalid = `8${barcode.slice(1)}`;
  await enter('Boleto code', invalid);
  expect(permission).not.toHaveBeenCalled();
  await press('Scan barcode');
  expect(await screen.findByRole('alert')).toHaveTextContent(/Enter the code manually/);
  expect(screen.getByLabelText('Boleto code')).toHaveDisplayValue(invalid);
  await press('Check code');
  expect(screen.getByRole('alert')).toHaveTextContent(/Invalid boleto barcode/);
  expect(request).not.toHaveBeenCalled();
  await enter('Boleto code', barcode);
  await press('Check code');
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({ payment_code: code });
  expect(screen.getByText('Principal · R$ 100,01')).toBeVisible();
  expect(props.onSave).not.toHaveBeenCalled();
  await press('Review schedule');
  expect(props.onSave).toHaveBeenCalledWith({ ...bill, payment_code: code, expense_details: '' },
    { timing: 'schedule', settlement_date: '2026-12-24' });
});

test('a pasted variable line requires details and converts BRL exactly, never rounding or truncating', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ payment_code: variable, source: 'typed', bill: null, encoded_amount_centavos: null }));
  await render(<PaymentForm {...props} scheduleEnabled={false} />);
  expect(screen.queryByRole('checkbox', { name: 'Schedule for later' })).toBeNull();
  await enter('Boleto code', `00190.00033 ${variable.slice(10)}`);
  await press('Check code');
  await press('Save draft');
  expect(screen.getByRole('alert')).toHaveTextContent(/printed due date/);
  await enter('Payee name', ' Loja ');
  await enter('CNPJ or CPF', '123.456.789-00');
  await pick('Due date');
  for (const malformed of ['0,00', '1.234', '-1', '1e3', '92233720368547758,08']) {
    await enter('Amount (R$)', malformed);
    await press('Pay now');
    expect(screen.getByRole('alert')).toHaveTextContent(/positive amount/);
  }
  expect(props.onSave).not.toHaveBeenCalled();
  await enter('Amount (R$)', '90071992547409,93');
  expect(screen.getByText('Principal · R$ 90.071.992.547.409,93')).toBeVisible();
  await press('Save draft');
  expect(props.onSave).toHaveBeenCalledWith({ payment_code: variable, payee_name: 'Loja', payee_document: '123.456.789-00',
    due_date: '2026-12-24', amount_centavos: '9007199254740993', expense_details: '' }, null);
  await enter('Amount (R$)', '0001.2');
  await press('Pay now');
  expect(props.onSave).toHaveBeenLastCalledWith(expect.objectContaining({ amount_centavos: '120' }), { timing: 'now' });
});

test('auto-fill leaves the chosen São Paulo date intact and locks the encoded amount', async () => {
  const request = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(demo));
  await render(<PaymentForm {...props} />);
  await toggleSchedule();
  await pick('Requested date (São Paulo)');
  await press('Auto-fill');
  expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({ demo: '1', timing: 'schedule' });
  expect(screen.queryByLabelText('Amount (R$)')).toBeNull();
  await press('Review schedule');
  expect(props.onSave).toHaveBeenCalledWith({ ...bill, payment_code: code, expense_details: 'Supplies' },
    { timing: 'schedule', settlement_date: '2026-12-24' });
});

test('a different typed boleto saves without the auto-filled expense', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(demo))
    .mockResolvedValueOnce(json({ payment_code: variable, source: 'typed', bill: null, encoded_amount_centavos: null }));
  await render(<PaymentForm {...props} />);
  await press('Auto-fill');
  expect(screen.getByLabelText('Expense details')).toHaveDisplayValue('Supplies');
  await enter('Boleto code', variable);
  await press('Check code');
  await enter('Payee name', 'Loja');
  await enter('CNPJ or CPF', '123.456.789-00');
  await pick('Due date');
  await enter('Amount (R$)', '12,34');
  await press('Save draft');
  expect(props.onSave).toHaveBeenCalledWith(expect.objectContaining({ payment_code: variable, expense_details: '' }), null);
});

test('formatting and rechecking the same boleto preserve edited expense details', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(demo)).mockResolvedValueOnce(json(demo));
  await render(<PaymentForm {...props} />);
  await press('Auto-fill');
  await enter('Expense details', 'Office paper');
  await enter('Boleto code', `${code.slice(0, 5)}.${code.slice(5, 10)} ${code.slice(10)}`);
  expect(screen.getByLabelText('Expense details')).toHaveDisplayValue('Office paper');
  await press('Auto-fill');
  await press('Save draft');
  expect(props.onSave).toHaveBeenCalledWith({ ...bill, payment_code: code, expense_details: 'Office paper' }, null);
});

test('a failed replacement preserves checked details; an edited code cannot submit them', async () => {
  jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json(known)).mockRejectedValueOnce(new Error('offline'));
  await render(<PaymentForm {...props} />);
  await enter('Boleto code', code);
  expect(screen.queryByRole('button', { name: 'Pay now' })).toBeNull();
  await press('Check code');
  expect(screen.queryByLabelText('Payee name')).toBeNull();
  await enter('Expense details', 'Keep this');
  await press('Auto-fill');
  expect(failed).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Papelaria')).toBeVisible();
  expect(screen.getByLabelText('Expense details')).toHaveDisplayValue('Keep this');
  await enter('Boleto code', variable);
  expect(screen.queryByRole('button', { name: 'Pay now' })).toBeNull();
  expect(screen.queryByText('Save draft')).toBeNull();
  await press('Discard draft');
  expect(props.onCancel).toHaveBeenCalledTimes(1);
  expect(props.onSave).not.toHaveBeenCalled();
});

test('late lookup cannot replace a newer edit or unlock saving', async () => {
  const pending = Promise.withResolvers<Response>();
  jest.spyOn(globalThis, 'fetch').mockReturnValueOnce(pending.promise);
  await render(<PaymentForm {...props} />);
  await enter('Boleto code', code);
  await press('Check code');
  await enter('Boleto code', variable);
  await act(async () => { pending.resolve(json(known)); });
  expect(screen.getByLabelText('Boleto code')).toHaveDisplayValue(variable);
  expect(screen.queryByRole('button', { name: 'Pay now' })).toBeNull();
  expect(screen.queryByText('Save draft')).toBeNull();
});

test('saved fields stay locked, busy prevents actions and scheduling needs a date before review', async () => {
  const saved = { draft_id: draftId, payment_id: 'payment', payment_code: code, bill, expense_details: 'Filed' };
  await render(<PaymentForm {...props} saved={saved} busy />);
  expect(screen.getByRole('button', { name: 'Pay now' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Cancel draft' })).toBeDisabled();
  await screen.rerender(<PaymentForm {...props} saved={saved} />);
  expect(screen.queryByLabelText('Boleto code')).toBeNull();
  expect(screen.queryByText('Scan barcode')).toBeNull();
  expect(screen.queryByText('Save draft')).toBeNull();
  await toggleSchedule();
  expect(screen.getByRole('checkbox', { name: 'Schedule for later' })).toBeChecked();
  expect(screen.queryByRole('button', { name: 'Pay now' })).toBeNull();
  await press('Review schedule');
  expect(screen.getByRole('alert')).toHaveTextContent('Choose a requested payment date.');
  await pick('Requested date (São Paulo)');
  await toggleSchedule();
  expect(screen.getByRole('checkbox', { name: 'Schedule for later' })).not.toBeChecked();
  expect(screen.queryByRole('button', { name: 'Requested date (São Paulo)' })).toBeNull();
  expect(props.onSave).not.toHaveBeenCalled();
  await press('Pay now');
  expect(props.onSave).toHaveBeenCalledWith({ ...bill, payment_code: code, expense_details: 'Filed' }, { timing: 'now' });
  await press('Cancel draft');
  expect(props.onCancel).toHaveBeenCalledTimes(1);
});

test('canceled, unsupported and oversized selections never open a file or send a request', async () => {
  const request = jest.spyOn(globalThis, 'fetch');
  jest.mocked(getDocumentAsync).mockResolvedValueOnce({ canceled: true, assets: null })
    .mockResolvedValueOnce({ canceled: false, assets: [{ ...asset, name: 'bill.xml.exe' }] })
    .mockResolvedValueOnce({ canceled: false, assets: [{ ...asset, size: 10_000_001 }] });
  await render(<PaymentForm {...props} />);
  await enter('Boleto code', variable);
  await press('Upload file');
  expect(screen.queryByRole('alert')).toBeNull();
  await press('Upload file');
  expect(screen.getByRole('alert')).toHaveTextContent(/10 MB/);
  await press('Upload file');
  expect(screen.getByLabelText('Boleto code')).toHaveDisplayValue(variable);
  expect(mockOpen).not.toHaveBeenCalled();
  expect(request).not.toHaveBeenCalled();
});

test.each(['native', 'web'])('uploads raw %s bytes and uses only the returned boleto', async platform => {
  const bytes = new Uint8Array([0, 255, 127]);
  const handle = { size: bytes.length, readBytes: jest.fn().mockResolvedValue(bytes), close: jest.fn() };
  mockOpen.mockReturnValue(handle);
  const file = platform === 'web' ? { size: bytes.length, arrayBuffer: async () => bytes.buffer } as File : undefined;
  jest.mocked(getDocumentAsync).mockResolvedValueOnce({ canceled: false, assets: [{ ...asset, file }] });
  const request = jest.spyOn(globalThis, 'fetch').mockResolvedValueOnce(json({ ...known, source: 'upload' }));
  await render(<PaymentForm {...props} />);
  await press('Upload file');
  if (platform === 'native') {
    expect(handle.readBytes).toHaveBeenCalledWith(4);
    expect(handle.close).toHaveBeenCalledTimes(1);
  } else expect(mockOpen).not.toHaveBeenCalled();
  const sent = request.mock.calls[0][1];
  expect(sent?.headers).toEqual(expect.objectContaining({ 'X-File-Extension': '.xml' }));
  expect(new Uint8Array(sent?.body as ArrayBuffer)).toEqual(bytes);
  expect(screen.getByLabelText('Boleto code')).toHaveDisplayValue(code);
  expect(screen.getByText('Papelaria')).toBeVisible();
});
