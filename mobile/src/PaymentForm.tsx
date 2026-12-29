import { Camera } from 'expo-camera';
import { getDocumentAsync, type DocumentPickerAsset } from 'expo-document-picker';
import { File, FileMode } from 'expo-file-system';
import { useLayoutEffect, useRef, useState } from 'react';
import { Keyboard, Platform, Pressable, StyleSheet, Text, TextInput, type TextInputProps, View } from 'react-native';

import { lookupBoleto, uploadBoleto, type Fields, type Lookup, type SavedDraft, type Timing } from './api';
import { BarcodeScanner } from './BarcodeScanner';
import { barcodeLine } from './boleto';
import { DueDate } from './DueDate';
import { brl, colors, space } from './theme';

type Props = {
  token: string;
  draftId: string;
  saved: SavedDraft | null;
  scheduleEnabled: boolean;
  initialDate?: string;
  busy: boolean;
  run: (work: () => Promise<void>) => void;
  onSave: (fields: Fields, timing: Timing | null) => void;
  onCancel: () => void;
  visible: boolean;
  onPicking: (active: boolean) => void;
};

function centavos(input: string) {
  const match = /^(\d{1,17})(?:[.,](\d{1,2}))?$/.exec(input.trim());
  if (!match) return '';
  const digits = (match[1] + (match[2] ?? '').padEnd(2, '0')).replace(/^0+/, '');
  return digits.length === 19 && digits > '9223372036854775807' ? '' : digits;
}

function validDay(value: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(value) && !value.startsWith('0000') &&
    Number.isFinite(Date.parse(value)) && new Date(value).toISOString().startsWith(value);
}

const maxBytes = 10_000_000;
const fileHint = 'Choose one PDF, XML, JPG or PNG up to 10 MB.';

async function readDocument(asset: DocumentPickerAsset) {
  const extension = asset.name.match(/\.(xml|pdf|jpg|png)$/i)?.[0].toLowerCase();
  if (!extension || (asset.size !== undefined && asset.size > maxBytes)) return null;
  let bytes: Uint8Array;
  if (asset.file) {
    if (asset.file.size > maxBytes) return null;
    bytes = new Uint8Array(await asset.file.arrayBuffer());
  } else {
    const handle = new File(asset.uri).open(FileMode.ReadOnly);
    try {
      const size = handle.size;
      if (size === null || size <= 0 || size > maxBytes) return null;
      bytes = await handle.readBytes(size + 1);
      if (bytes.length !== size) return null;
    } finally {
      handle.close();
    }
  }
  if (!bytes.length || bytes.length > maxBytes || (asset.size !== undefined && bytes.length !== asset.size)) return null;
  return { extension, bytes };
}

export function PaymentForm(props: Props) {
  return <Editor key={props.draftId} {...props} />;
}

function Editor({ token, draftId, saved, scheduleEnabled, initialDate, busy, run, onSave, onCancel, onPicking, visible }: Props) {
  const [scanning, setScanning] = useState(false);
  const [code, setCode] = useState('');
  const [lookup, setLookup] = useState<Lookup | null>(null);
  const [name, setName] = useState('');
  const [document, setDocument] = useState('');
  const [amount, setAmount] = useState('');
  const [due, setDue] = useState('');
  const [expense, setExpense] = useState('');
  const [schedule, setSchedule] = useState(!!initialDate);
  const [requested, setRequested] = useState(initialDate ?? '');
  const [error, setError] = useState('');
  const revision = useRef(0);
  useLayoutEffect(() => () => { revision.current++; }, [token, saved]);

  const scheduled = scheduleEnabled && schedule;
  const canonical = code.replace(/[ .-]/g, '');
  const checked = saved ?? (lookup?.payment_code === canonical ? lookup : null);
  const bill = checked?.bill;
  const fixed = bill?.amount_centavos ?? lookup?.encoded_amount_centavos;
  const principal = fixed ?? centavos(amount);

  async function pick(request: number) {
    onPicking(true);
    const picked = await getDocumentAsync({ base64: false, copyToCacheDirectory: false }).finally(() => onPicking(false));
    if (picked.canceled) return;
    const [asset] = picked.assets;
    try {
      if (request !== revision.current) return;
      const file = picked.assets.length === 1 && await readDocument(asset);
      if (request !== revision.current) return;
      if (!file) {
        setError(fileHint);
        return;
      }
      return uploadBoleto(token, draftId, file.extension, file.bytes);
    } finally {
      if (asset?.file) URL.revokeObjectURL?.(asset.uri);
    }
  }

  function scan() {
    Keyboard.dismiss();
    run(async () => {
      setError('');
      const request = ++revision.current;
      onPicking(true);
      try {
        const permission = await Camera.requestCameraPermissionsAsync();
        if (request !== revision.current) return;
        if (permission.granted) setScanning(true);
        else setError('Camera access denied. Enter the code manually or enable camera access in Settings.');
      } catch {
        if (request === revision.current) setError('Camera unavailable. Enter the code manually.');
      } finally {
        onPicking(false);
      }
    });
  }

  function check(source: 'typed' | 'demo' | 'upload', scanned?: string) {
    run(async () => {
      setError('');
      const request = ++revision.current;
      const entered = scanned ?? (source === 'typed' && canonical.length === 44 ? barcodeLine(canonical) : code);
      if (entered === null) return setError('Invalid boleto barcode. Check the digits or enter the 47-digit line.');
      if (scanned) setCode(scanned);
      const result = source === 'upload' ? await pick(request) : await lookupBoleto(token, draftId, source === 'demo'
        ? { demo: '1', timing: scheduled ? 'schedule' : 'now' } : { payment_code: entered });
      if (!result || request !== revision.current) return;
      if (source === 'typed' && result.payment_code !== entered.replace(/[ .-]/g, '')) {
        setError('The returned boleto does not match the entered code.');
        return;
      }
      setCode(result.payment_code);
      setLookup(result);
      if (lookup?.payment_code !== result.payment_code) {
        setExpense(result.demo?.expense_details ?? '');
      } else if (!result.demo) return;
      setName(result.demo?.payee_name ?? '');
      setDocument(result.demo?.payee_document ?? '');
      setDue(result.demo?.due_date ?? '');
      setAmount('');
      if (result.demo && scheduled && !requested) setRequested(result.demo.settlement_date);
    });
  }

  function save(review: boolean) {
    if (!checked || busy) return;
    const payee = bill ?? { payee_name: name.trim(), payee_document: document.trim(), amount_centavos: principal, due_date: due };
    if (!bill && (!payee.payee_name || !payee.payee_document || !validDay(due))) {
      return setError('Enter the payee name, CNPJ or CPF and printed due date.');
    }
    if (!principal) return setError('Enter a positive amount with up to two decimal places, without thousands separators.');
    if (review && scheduled && !validDay(requested)) return setError('Choose a requested payment date.');
    setError('');
    onSave({ ...payee, payment_code: checked.payment_code, expense_details: saved?.expense_details ?? expense.trim() },
      !review ? null : scheduled ? { timing: 'schedule', settlement_date: requested } : { timing: 'now' });
  }

  function edit<T>(set: (value: T) => void, value: T) {
    if (busy) return;
    revision.current++;
    setError('');
    set(value);
  }

  function input(label: string, value: string, set: (text: string) => void, options: TextInputProps = {}) {
    return (
      <View style={styles.field}>
        <Text style={styles.label}>{label}</Text>
        <TextInput accessibilityLabel={label} style={styles.input} editable={!busy} value={value}
          onChangeText={text => edit(set, text)} autoCorrect={false} placeholderTextColor={colors.muted} {...options} />
      </View>
    );
  }

  function action(label: string, onPress: () => void, primary = false, disabled = false, selected?: boolean) {
    return (
      <Pressable accessibilityRole="button" accessibilityState={{ selected }} disabled={busy || disabled} onPress={onPress}
        style={({ pressed }) => [styles.button, primary && styles.primary, selected && styles.selected,
          (pressed || busy || disabled) && styles.dim]}>
        <Text style={[styles.action, primary && styles.white]}>{label}</Text>
      </Pressable>
    );
  }

  return (
    <View style={styles.group}>
      {saved ? <Text selectable style={styles.label}>Boleto code · {saved.payment_code}</Text> : (
        <>
          {input('Boleto code', code, setCode, { testID: 'boleto-code', keyboardType: 'number-pad', multiline: true, placeholder: '47-digit line or 44-digit barcode' })}
          <View style={styles.row}>
            {Platform.OS !== 'web' && action('Scan barcode', scan)}
            {action('Check code', () => check('typed'), false, !code.trim() || !!checked)}
          </View>
          <View style={styles.row}>
            {action('Upload file', () => check('upload'))}
            {action('Auto-fill', () => check('demo'))}
          </View>
          <Text style={styles.note}>{fileHint} Upload reads test metadata, not images. Pix and utility bills aren’t supported.</Text>
          {scanning && visible && !busy && <BarcodeScanner onClose={() => setScanning(false)}
            onRead={line => { setScanning(false); check('typed', line); }} />}
        </>
      )}
      {checked && (
        <>
          {bill ? (
            <View style={styles.field}>
              <Text style={styles.heading}>{bill.payee_name}</Text>
              <Text selectable style={styles.label}>CNPJ or CPF · {bill.payee_document}</Text>
              <Text style={styles.label}>Due date · {bill.due_date.split('-').reverse().join('/')}</Text>
            </View>
          ) : (
            <>
              <Text style={styles.note}>Check the details before saving. Saving locks them even if you cancel the draft.</Text>
              {input('Payee name', name, setName, { maxLength: 160 })}
              {input('CNPJ or CPF', document, setDocument, { autoCapitalize: 'characters' })}
              {!fixed && input('Amount (R$)', amount, setAmount, { keyboardType: 'decimal-pad', placeholder: '0,00' })}
              {!busy && <DueDate label="Due date" value={due} onChange={day => edit(setDue, day)} />}
            </>
          )}
          {saved ? !!saved.expense_details && <Text style={styles.label}>{saved.expense_details}</Text> :
            input('Expense details', expense, setExpense, { multiline: true, maxLength: 500, placeholder: 'Optional' })}
          <Text style={styles.heading}>Principal · {principal ? brl(principal) : '—'}</Text>
        </>
      )}
      {scheduleEnabled && (
        <View style={styles.row}>
          {action('Pay now', () => edit(setSchedule, false), false, false, !scheduled)}
          {action('Schedule', () => edit(setSchedule, true), false, false, scheduled)}
        </View>
      )}
      {scheduled && !busy && <DueDate label="Requested date (São Paulo)" value={requested} onChange={day => edit(setRequested, day)} />}
      {!!error && <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={styles.error}>{error}</Text>}
      {checked && action(saved ? 'Review' : 'Save & review', () => save(true), true)}
      <View style={styles.row}>
        {!saved && checked && action('Save draft', () => save(false))}
        {action(saved ? 'Cancel draft' : 'Discard draft', onCancel)}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  group: { gap: space.sm, marginTop: space.md },
  field: { gap: space.xs },
  row: { flexDirection: 'row', flexWrap: 'wrap', gap: space.xs },
  heading: { color: colors.ink, fontSize: 18, fontWeight: '600' },
  label: { color: colors.ink, fontSize: 15 },
  note: { color: colors.muted, fontSize: 14 },
  error: { color: colors.error, fontSize: 15 },
  input: { minHeight: 44, padding: space.sm, color: colors.ink, backgroundColor: colors.white,
    borderWidth: 1, borderColor: colors.border, borderRadius: 8, fontSize: 16 },
  button: { minHeight: 44, flexGrow: 1, alignItems: 'center', justifyContent: 'center', paddingHorizontal: space.sm, borderRadius: 10 },
  action: { color: colors.accent, fontSize: 15, fontWeight: '600', textAlign: 'center' },
  selected: { backgroundColor: colors.blueWash },
  primary: { backgroundColor: colors.accent },
  white: { color: colors.white },
  dim: { opacity: 0.55 },
});
