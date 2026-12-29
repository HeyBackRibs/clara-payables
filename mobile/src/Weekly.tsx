import { CryptoDigestAlgorithm, digestStringAsync, randomUUID } from 'expo-crypto';
import Check from 'lucide-react-native/icons/check';
import { useLayoutEffect, useRef, useState } from 'react';
import { AppState, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import * as api from './api';
import { DueDate } from './DueDate';
import { pendingKey, store } from './pending';
import { PageHeader, type ScreenProps } from './Screen';
import { brl, colors, space } from './theme';

type Props = ScreenProps & {
  data: api.WeeklyData;
  token: string;
  recovery: api.ApprovalRef | null;
  onWeek: (day: string) => void;
  onOpen: (target: api.ApprovalRef) => void;
  onAccessDenied: () => void;
  deliveredId?: string;
  recovered?: boolean;
  onReviewed: (receipt: api.WeeklyReceipt, recovered: boolean) => void;
};

type Status = 'checking' | 'ready' | 'sending' | 'unknown' | 'storage';
type Action = 'check' | 'send' | 'forget';
// A returning screen must wait for the original write before checking its receipt.
const inFlight = new Map<string, Promise<void>>();

function day(iso: string) {
  return iso.split('-').reverse().join('/');
}

function validDay(iso: string) {
  return /^\d{4}-\d{2}-\d{2}$/.test(iso) && Number.isFinite(Date.parse(iso)) &&
    new Date(iso).toISOString().startsWith(iso);
}

function button(label: string, press: () => void, disabled = false, primary = false) {
  return (
    <Pressable accessibilityRole="button" disabled={disabled} onPress={press}
      style={({ pressed }) => [styles.button, primary && styles.primary, (pressed || disabled) && styles.dim]}>
      <Text style={[styles.action, primary && styles.light]}>{label}</Text>
    </Pressable>
  );
}

function checkbox(label: string, checked: boolean | 'mixed', toggle: () => void) {
  return (
    <Pressable accessibilityRole="checkbox" accessibilityLabel={label} aria-checked={checked} onPress={toggle} style={styles.checkRow}>
      <View style={[styles.box, !!checked && styles.checked]}>
        {checked === 'mixed' ? <View style={styles.dash} /> : checked && <Check size={17} color={colors.white} />}
      </View>
      <Text style={styles.choice}>{label}</Text>
    </Pressable>
  );
}

function Bill({ bill, quote, selected, toggle }: {
  bill: api.WeeklyBill; quote?: api.WeeklyQuote; selected?: boolean; toggle?: () => void;
}) {
  const name = bill.payee_name || 'Payee not listed';
  return (
    <View style={styles.bill}>
      {toggle ? checkbox(`${name} · ${bill.bill_id}`, !!selected, toggle) : <Text style={styles.value}>{name} · {bill.bill_id}</Text>}
      {bill.payee_document && <Text style={styles.note}>{bill.payee_document}</Text>}
      <Text style={styles.note}>Due {day(bill.due_date)} · Principal {brl(bill.amount_centavos)}</Text>
      {bill.reason && <Text style={styles.problem}>{bill.reason}</Text>}
      {quote && (quote.rejection_code || quote.quote_centavos === null ? (
        <Text style={styles.problem}>{quote.message || 'Quote unavailable'}{quote.rejection_code && ` · ${quote.rejection_code}`}</Text>
      ) : (
        <>
          <Text style={styles.value}>Reviewed amount {brl(quote.quote_centavos)}</Text>
          {quote.fine_centavos !== null && <Text style={styles.note}>Fine {brl(quote.fine_centavos)}</Text>}
          {quote.interest_centavos !== null && <Text style={styles.note}>Interest {brl(quote.interest_centavos)}</Text>}
        </>
      ))}
    </View>
  );
}

function Run({ data, user, token, onWeek, onOpen, onReviewed, onAccessDenied, recovery, deliveredId }: Props) {
  const { review, week_start, week_end, eligible, excluded } = data;
  const key = pendingKey('review', data.workspace_id, user.user_id);
  const [week, setWeek] = useState(week_start);
  const [date, setDate] = useState(data.requested_date);
  const [failed] = useState(() => review?.retry_of_batch_id ? new Set(review.retry_eligible_ids) : null);
  const [selection, setSelection] = useState(() => new Set(failed ? data.selected.filter(id => failed.has(id)) : data.selected));
  const [separate, setSeparate] = useState(false);
  const [edited, setEdited] = useState(false);
  const [status, setStatus] = useState<Status>('checking');
  const [error, setError] = useState('');
  const mounted = useRef(false);
  const pending = useRef<string | null>(null);
  const active = () => mounted.current && AppState.currentState === 'active';

  useLayoutEffect(() => {
    mounted.current = true;
    void (inFlight.get(key) ?? Promise.resolve()).then(() => run('check'));
    return () => { mounted.current = false; };
  }, []);

  async function request(action: Action) {
    const saved = await store.getItemAsync(key);
    if (!active()) return;
    // Legacy IDs without a fingerprint can be looked up but never replayed.
    const [original, fingerprint, ...extra] = saved?.split(':') ?? [];
    if ((pending.current !== null && pending.current !== saved) ||
        (saved !== null && !api.isRequestId(original)) || extra.length ||
        (fingerprint !== undefined && !/^[a-f0-9]{64}$/.test(fingerprint))) {
      throw new Error('Invalid saved review request');
    }
    // Only the loaded destination (or an acknowledged replacement) can consume the receipt.
    if (action === 'check' && saved && original === deliveredId) {
      await store.deleteItemAsync(key);
      if (active()) setStatus('ready');
      return;
    }
    const post = action === 'send' && saved === pending.current;
    if (!post && !saved) {
      setStatus('ready');
      return;
    }
    pending.current = saved;
    let id = original;
    let receipt: api.WeeklyReceipt | undefined;
    if (post) {
      const instructions: Omit<api.WeeklyRequest, 'request_id'> = {
        week_start, requested_date: date, bill_id: [...selection].sort(),
        ...(review && { prior_batch_id: review.batch_id }), ...(separate && { new_run: 'yes' }),
      };
      const digest = await digestStringAsync(CryptoDigestAlgorithm.SHA256, JSON.stringify(instructions));
      if (!active()) return;
      if (saved && fingerprint !== digest) {
        setError('Cannot verify the original instructions. Restore the same week, boletos, date and run, or check the original review.');
        setStatus('unknown');
        return;
      }
      if (!saved) {
        id = randomUUID().toLowerCase();
        if (!api.isRequestId(id)) throw new Error('Invalid review ID');
        const record = `${id}:${digest}`;
        await store.setItemAsync(key, record);
        if (!active()) return;
        pending.current = record;
      }
      try {
        receipt = await api.reviewWeekly(token, { request_id: id, ...instructions });
      } catch (problem) {
        if (problem instanceof api.ApiError) {
          if ([401, 403].includes(problem.status)) return onAccessDenied();
          if (!active()) return;
          // A cutoff can invalidate a retry even when the original review succeeded.
          const staleRetry = saved !== null && problem.status === 409 && problem.code === 'STALE_REVIEW';
          if (!staleRetry && [400, 409].includes(problem.status) && problem.code && problem.code !== 'IDEMPOTENCY_PAYLOAD_CONFLICT') {
            await store.deleteItemAsync(key);
            pending.current = null;
            setError(problem.message);
            setStatus('ready');
            return;
          }
        }
      }
    }
    if (!active()) return;
    const recovered = saved !== null || !receipt;
    if (!receipt) {
      setStatus('checking');
      try {
        receipt = await api.weeklyReceipt(id);
      } catch (problem) {
        if (problem instanceof api.ApiError && [401, 403].includes(problem.status)) return onAccessDenied();
        if (!active()) return;
        if (action === 'forget' && problem instanceof api.ApiError && problem.status === 404) {
          // Another operator's cookie also produces a 404 for this receipt.
          const session = await api.getSession(new AbortController().signal).catch(() => null);
          if (!active()) return;
          if (session?.csrf_token !== token || session.user?.role !== 'operator' ||
              session.user.user_id !== user.user_id || session.user.email !== user.email) {
            return onAccessDenied();
          }
          if (await store.getItemAsync(key) !== saved) throw new Error('Saved review changed');
          if (!active()) return;
          await store.deleteItemAsync(key);
          if (!active()) return;
          pending.current = null;
          onWeek(week_start);
          return;
        }
        setStatus('unknown');
        return;
      }
    }
    if (active()) onReviewed(receipt, recovered);
  }

  function run(action: Action) {
    if (!active() || inFlight.has(key)) return;
    setStatus(action === 'send' ? 'sending' : 'checking');
    setError('');
    if (action === 'send') setEdited(true);
    const work = request(action).catch(() => {
      if (active()) setStatus('storage');
    }).finally(() => { inFlight.delete(key); });
    inFlight.set(key, work);
  }

  if (status === 'storage') return (
    <View>
      <Text accessibilityRole="alert" style={styles.problem}>Could not access the saved review request.</Text>
      {button('Try again', () => run('check'))}
    </View>
  );
  if (status === 'checking' || status === 'sending') return (
    <Text accessibilityLiveRegion="polite" style={styles.note}>{status === 'sending' ? 'Reviewing…' : 'Checking reviews…'}</Text>
  );

  const retry = !!review?.retry_of_batch_id && !separate;
  const scopeSize = retry && failed ? failed.size : eligible.length;
  const current = status === 'ready' && !edited && !review?.stale ? review : null;
  const quotes = new Map(current?.quotes.map(quote => [quote.bill_id, quote]));
  const preview = current?.is_scheduled ? !data.schedule_enabled || date <= data.today : date !== data.today;
  const validDate = validDay(date) && date >= data.today;
  const choosingWeek = week !== week_start;

  function select(ids: Set<string>) {
    setSelection(ids);
    setEdited(true);
  }

  return (
    <View style={styles.group}>
      <DueDate label="Week containing" value={week} onChange={setWeek} />
      {choosingWeek && button('View week', () => onWeek(week), !validDay(week), true)}
      <View style={styles.row}>
        {data.previous_week && button('Previous week', () => onWeek(data.previous_week!))}
        {data.next_week && button('Next week', () => onWeek(data.next_week!))}
      </View>
      <Text accessibilityRole="header" style={styles.heading}>Due {day(week_start)} – {day(week_end)}</Text>
      {status === 'unknown' && (
        <>
          <Text accessibilityRole="alert" style={styles.problem}>Review status unknown. Check again or select the original week, boletos and date to retry the same request.</Text>
          {button('Check status', () => run('check'))}
          <Text style={styles.note}>Can’t restore the original run? Check once more and forget this request only if no receipt is found. The draft may still appear later. Reload and inspect the week before reviewing again.</Text>
          {button('Check and forget if missing', () => run('forget'))}
        </>
      )}
      {!choosingWeek && (
        <>
          <Text style={styles.note}>Review saves a draft. No funds are reserved or payments scheduled.</Text>
          {!data.execution_enabled && <Text style={styles.problem}>Batch submission is paused.</Text>}
          {review?.retry_of_batch_id && (
            <>
              <Text style={styles.note}>Retry only failed items from batch {review.retry_of_batch_id}, or start a separate run.</Text>
              {checkbox('Start a separate run', separate, () => {
                setSeparate(!separate);
                select(new Set(separate ? data.selected.filter(id => failed?.has(id)) : []));
              })}
            </>
          )}
          <DueDate label="Payment date" value={date} onChange={value => { setDate(value); setEdited(true); }} />
          {!validDate && <Text style={styles.problem}>Choose {day(data.today)} or later (São Paulo).</Text>}
          {!!error && <Text accessibilityRole="alert" style={styles.problem}>{error}</Text>}
          {review && !current && status === 'ready' && !error && (
            <Text accessibilityRole="alert" style={styles.problem}>Review out of date. Check the selection and payment date, then review again.</Text>
          )}
          {current && (
            <View style={styles.summary}>
              <Text style={styles.value}>{current.total_centavos === null ? 'Review incomplete' : `Total ${brl(current.total_centavos)}`}</Text>
              <Text style={styles.note}>Effective settlement: {day(current.effective_settlement_date)}</Text>
              {current.total_centavos === null ? (
                <Text style={styles.problem}>{current.quotes.length !== selection.size || current.quotes.some(q => q.quote_centavos === null)
                  ? 'Correct or remove unavailable items and review again.' : 'Total exceeds the supported amount. Remove items and review again.'}</Text>
              ) : (
                <>
                  {preview && <Text style={styles.problem}>Preview only. Scheduling is unavailable. Choose today and review again for immediate payment.</Text>}
                  {!preview && current.is_scheduled && <Text style={styles.note}>If confirmed, release is at 08:00 São Paulo time on the effective date.</Text>}
                  {!preview && data.execution_enabled && !recovery &&
                    button('View batch', () => onOpen({ kind: 'batch', id: current.batch_id }), false, true)}
                </>
              )}
            </View>
          )}
          <Text accessibilityRole="header" style={styles.heading}>Eligible boletos ({eligible.length})</Text>
          {scopeSize > 0 && checkbox(retry ? 'Select all failed items' : 'Select all eligible boletos',
            selection.size === scopeSize || (selection.size > 0 && 'mixed'),
            () => select(selection.size === scopeSize ? new Set() : retry && failed ? failed : new Set(eligible.map(bill => bill.bill_id))))}
          <Text accessibilityLiveRegion="polite" style={styles.note}>{selection.size} selected</Text>
          {button(status === 'unknown' ? 'Retry same request' : 'Review', () => run('send'), !selection.size || !validDate, !current?.total_centavos)}
          {!eligible.length && <Text style={styles.note}>No eligible boletos are due this week.</Text>}
          {eligible.map(bill => {
            const id = bill.bill_id;
            if (retry && !failed?.has(id)) return (
              <View key={id}>
                <Bill bill={bill} />
                <Text style={styles.note}>Available in a separate run only.</Text>
              </View>
            );
            return (
              <Bill key={id} bill={bill} quote={quotes.get(id)} selected={selection.has(id)} toggle={() => {
                const next = new Set(selection);
                if (next.has(id)) next.delete(id);
                else next.add(id);
                select(next);
              }} />
            );
          })}
          <Text accessibilityRole="header" style={styles.heading}>Excluded bills ({excluded.length})</Text>
          {excluded.map(bill => <Bill key={bill.bill_id} bill={bill} quote={quotes.get(bill.bill_id)} />)}
        </>
      )}
    </View>
  );
}

export function Weekly(props: Props) {
  const { data, user, refreshing, onRefresh, onLogout, recovery, onOpen } = props;
  const operator = user.role === 'operator' && data.viewer_role === user.role && data.viewer_user_id === user.user_id && data.viewer_email === user.email;
  return (
    <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}>
      <PageHeader title="Weekly run" subtitle="São Paulo" refreshing={refreshing} onRefresh={onRefresh} onLogout={onLogout} />
      {operator && !refreshing && (
        <>
          {recovery && button('Recover submission', () => onOpen(recovery), false, true)}
          {props.recovered && <Text accessibilityRole="alert" style={styles.note}>Recovered the original review. Later edits were not applied.</Text>}
          <Run {...props} />
        </>
      )}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl, gap: space.sm },
  group: { gap: space.sm },
  row: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', gap: space.sm },
  button: { minHeight: 44, justifyContent: 'center', alignItems: 'center', paddingVertical: space.sm },
  action: { fontSize: 15, fontWeight: '600', color: colors.accent, textAlign: 'center' },
  primary: { backgroundColor: colors.accent, paddingHorizontal: space.md, borderRadius: 8 },
  light: { color: colors.white },
  dim: { opacity: 0.55 },
  heading: { marginTop: space.sm, fontSize: 18, color: colors.ink, fontWeight: '600' },
  value: { color: colors.ink, fontWeight: '600', fontSize: 16, fontVariant: ['tabular-nums'] },
  note: { fontSize: 14, color: colors.muted },
  problem: { fontSize: 15, color: colors.error },
  summary: { backgroundColor: colors.blueWash, borderRadius: 12, padding: space.md, gap: space.sm },
  bill: { paddingVertical: space.sm, gap: space.xs, borderTopWidth: 1, borderTopColor: colors.rule },
  checkRow: { minHeight: 44, flexDirection: 'row', alignItems: 'center', gap: space.sm },
  choice: { flex: 1, color: colors.ink, fontWeight: '600', fontSize: 16 },
  box: { width: 22, height: 22, borderWidth: 1, borderColor: colors.border, borderRadius: 5, alignItems: 'center', justifyContent: 'center' },
  checked: { backgroundColor: colors.accent, borderColor: colors.accent },
  dash: { width: 12, height: 2, backgroundColor: colors.white },
});
