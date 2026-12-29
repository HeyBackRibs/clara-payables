import { randomUUID } from 'expo-crypto';
import { useLayoutEffect, useRef, useState, type ComponentRef } from 'react';
import { ActivityIndicator, AppState, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import * as api from './api';
import { PaymentForm } from './PaymentForm';
import { PaymentReview } from './PaymentReview';
import { pendingKey, store } from './pending';
import { colors, paymentStatus, space } from './theme';

export type PaymentTarget = {
  workspaceId: string;
  scheduleEnabled: boolean;
  row: api.PaymentRow | null;
  recovery?: { kind: 'start' | 'submit'; id: string };
};
type Props = PaymentTarget & {
  user: api.User; token: string; onClose: () => void; onAccessDenied: () => void;
  visible: boolean;
  onPicking: (active: boolean) => void;
};
type Step =
  | { kind: 'opening' }
  | { kind: 'start'; requestId: string }
  | { kind: 'edit'; draftId: string; saved: api.SavedDraft | null; initialDate?: string }
  | { kind: 'review'; saved: api.SavedDraft; quote: api.Quote; challenge: api.Challenge | null }
  | { kind: 'unknown'; paymentId: string }
  | { kind: 'result'; result: api.PaymentOutcome }
  | { kind: 'closed'; message: string };

// Finish an interrupted storage write before another screen can inspect the same key.
const inFlight = new Map<string, Promise<void>>();

function denied(error: unknown) {
  return error instanceof api.ApiError && (error.status === 401 || error.status === 403);
}

export function PaymentFlow({ user, token, workspaceId, scheduleEnabled, row, recovery, onClose, onAccessDenied, onPicking, visible }: Props) {
  const startKey = pendingKey('start', workspaceId, user.user_id);
  const submitKey = pendingKey('submit', workspaceId, user.user_id);
  const [step, setStep] = useState<Step>({ kind: 'opening' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [canceling, setCanceling] = useState(false);
  const mounted = useRef(false);
  const scroll = useRef<ComponentRef<typeof ScrollView>>(null);
  const active = () => mounted.current && AppState.currentState === 'active';

  function run(work: () => Promise<void>) {
    if (!active() || inFlight.has(submitKey)) return;
    setError('');
    setBusy(true);
    const task = work().catch(problem => {
      if (denied(problem)) onAccessDenied();
      else if (mounted.current) {
        setError(problem instanceof api.ApiError ? problem.message : 'Could not verify the request. Check the connection and try again.');
      }
    }).finally(() => {
      inFlight.delete(submitKey);
      if (mounted.current) setBusy(false);
    });
    inFlight.set(submitKey, task);
  }

  useLayoutEffect(() => {
    mounted.current = true;
    void (inFlight.get(submitKey) ?? Promise.resolve()).then(() => run(open));
    return () => { mounted.current = false; };
  }, []);

  useLayoutEffect(() => {
    scroll.current?.scrollTo({ y: 0, animated: false });
  }, [step.kind, error]);

  async function status(paymentId: string) {
    setStep({ kind: 'unknown', paymentId });
    setStep({ kind: 'result', result: await api.paymentStatusById(paymentId) });
  }

  async function start(requestId: string, mode: 'new' | 'lookup' | 'retry') {
    if (!api.isRequestId(requestId)) throw new TypeError('Invalid request ID');
    setStep({ kind: 'start', requestId });
    const draftId = mode === 'lookup' ? await api.draftReceipt(requestId) : await api.createDraft(token, requestId);
    if (!active()) return;
    // A creation replay can refer to a draft already saved or closed on another client.
    if (mode !== 'new') {
      try {
        const saved = await api.loadDraft(draftId);
        await store.deleteItemAsync(startKey);
        setStep({ kind: 'edit', draftId, saved });
        return;
      } catch (problem) {
        if (!(problem instanceof api.ApiError)) throw problem;
        if (problem.code === 'DRAFT_CLOSED') {
          await store.deleteItemAsync(startKey);
          setStep({ kind: 'closed', message: 'Draft closed. Check Payments for the current status.' });
          return;
        }
        if (problem.code !== 'DRAFT_NOT_FOUND') throw problem;
      }
    }
    setStep({ kind: 'edit', draftId, saved: null });
  }

  async function open() {
    const paymentId = await store.getItemAsync(submitKey);
    if (!active()) return;
    if (row) {
      if (row.status !== 'DRAFT' || !row.draft_id || paymentId === row.payment_id) return status(row.payment_id);
      if (paymentId) {
        setStep({ kind: 'closed', message: 'Select Recover payment in Payments before submitting a different draft.' });
        return;
      }
      const saved = await api.loadDraft(row.draft_id);
      if (saved.payment_id !== row.payment_id) throw new TypeError('Mismatched draft');
      setStep({ kind: 'edit', draftId: row.draft_id, saved });
      return;
    }
    // A previous screen can finish clearing storage while this one waits for its request.
    // A recovery tap must never be interpreted as permission to start another draft.
    if (recovery?.kind === 'submit') return status(recovery.id);
    if (paymentId) return status(paymentId);
    const previous = await store.getItemAsync(startKey);
    if (!active()) return;
    if (recovery) {
      if (previous && previous !== recovery.id) throw new TypeError('Draft reference changed');
      return start(recovery.id, 'lookup');
    }
    if (previous !== null) return start(previous, 'lookup');
    const requestId = randomUUID().toLowerCase();
    await store.setItemAsync(startKey, requestId);
    if (active()) await start(requestId, 'new');
  }

  async function save(fields: api.Fields, timing: api.Timing | null) {
    if (step.kind !== 'edit') return;
    const { draftId } = step;
    let saved = step.saved;
    if (!saved) {
      const paymentId = await api.saveDraft(token, draftId, fields).catch(async problem => {
        if (active() && (!(problem instanceof api.ApiError) || problem.status >= 500)) {
          const requestId = await store.getItemAsync(startKey);
          if (requestId) setStep({ kind: 'start', requestId });
        }
        throw problem;
      });
      if (!active()) return;
      saved = { draft_id: draftId, payment_id: paymentId, payment_code: fields.payment_code,
        expense_details: fields.expense_details, bill: fields };
      setStep({ ...step, saved });
      await store.deleteItemAsync(startKey);
    }
    if (!active()) return;
    if (!timing) return onClose();
    const quote = await api.quoteDraft(token, draftId, saved.payment_code, timing);
    const bill = saved.bill;
    if (quote.payment_id !== saved.payment_id || quote.principal_centavos !== bill.amount_centavos ||
        quote.due_date !== bill.due_date || quote.payee_name !== bill.payee_name ||
        quote.payee_document !== bill.payee_document.toUpperCase().replace(/[ ./-]/g, '')) {
      throw new TypeError('Mismatched quote');
    }
    setStep({ kind: 'review', saved, quote, challenge: null });
  }

  async function cancelDraft() {
    if (step.kind !== 'edit') return;
    await api.cancelDraft(token, step.draftId, !!step.saved);
    if (!step.saved) await store.deleteItemAsync(startKey);
    if (active()) onClose();
  }

  function editReviewed() {
    if (step.kind !== 'review') return;
    setStep({ kind: 'edit', draftId: step.saved.draft_id, saved: step.saved,
      initialDate: step.quote.is_scheduled ? step.quote.requested_date : undefined });
  }

  async function confirm(challenge: api.Challenge, code: string) {
    const id = challenge.payment_id;
    await store.setItemAsync(submitKey, id);
    if (!active()) return;
    try {
      const result = await api.confirmPayment(token, challenge, code);
      setStep({ kind: 'result', result });
    } catch (problem) {
      if (denied(problem) || !active()) throw problem;
      if (problem instanceof api.ApiError && problem.status < 500) {
        if (problem.code !== 'INVALID_OTP') editReviewed();
        await store.deleteItemAsync(submitKey);
        throw problem;
      }
      // Never retry a confirmation. Only the server can establish the outcome.
      await status(id);
    }
  }

  async function back() {
    if (step.kind !== 'review') return;
    if (step.challenge) await api.invalidateCode(token, step.challenge);
    editReviewed();
  }

  function action(label: string, work: () => Promise<void>) {
    return (
      <Pressable accessibilityRole="button" disabled={busy} onPress={() => run(work)}
        style={({ pressed }) => [styles.action, (busy || pressed) && styles.dim]}>
        <Text style={styles.link}>{label}</Text>
      </Pressable>
    );
  }

  function outcome(result: api.PaymentOutcome) {
    const id = result.payment_id;
    const payee = row?.payment_id === id && row.payee_name;
    const check = ['PROCESSING', 'PAID'].includes(result.status);
    const paused = result.schedule_paused && ['PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED'].includes(result.status);
    if (canceling) {
      return (
        <View style={styles.group}>
          <Text style={styles.title}>Cancel this payment?</Text>
          {!!payee && <Text style={styles.text}>{payee}</Text>}
          <Text style={styles.text}>Payment ID: {id}. You will need a new review to pay it later.</Text>
          {action('Keep payment', async () => setCanceling(false))}
          {action('Confirm cancellation', async () => {
            setCanceling(false);
            setStep({ kind: 'unknown', paymentId: id });
            setStep({ kind: 'result', result: await api.cancelPayment(token, id) });
          })}
        </View>
      );
    }
    return (
      <View style={styles.group}>
        <Text accessibilityRole="header" accessibilityLiveRegion="polite" style={styles.title}>{paymentStatus(result)}</Text>
        {!!payee && <Text style={styles.text}>{payee}</Text>}
        <Text style={styles.text}>Payment ID: {id}</Text>
        {paused && <Text style={styles.text}>This schedule will not run. Cancel it and submit a new review to pay.</Text>}
        {!paused && result.status === 'PENDING_APPROVAL' && <Text style={styles.text}>Waiting for a separate approver. No funds have been sent.</Text>}
        {result.status === 'AUTHORIZED' && <Text style={styles.text}>Execution is paused. No funds were sent.</Text>}
        {result.status === 'DRAFT' && <Text style={styles.text}>No submission is recorded yet. Check status again before reviewing this draft.</Text>}
        {result.status === 'PROCESSING' && <Text style={styles.text}>Funds are on hold. Check status without sending another payment.</Text>}
        {result.rejection_code && <Text style={styles.text}>Reason: {result.rejection_code}</Text>}
        {action('Check status', async () => {
          if (!check) return status(id);
          setStep({ kind: 'unknown', paymentId: id });
          setStep({ kind: 'result', result: await api.reconcilePayment(token, id) });
        })}
        {['PENDING_APPROVAL', 'AUTHORIZED', 'SCHEDULED', 'RETRY_SCHEDULED'].includes(result.status) &&
          action('Cancel payment', async () => setCanceling(true))}
        {action('Done', async () => {
          if (await store.getItemAsync(submitKey) === id) await store.deleteItemAsync(submitKey);
          if (active()) onClose();
        })}
      </View>
    );
  }

  const title = step.kind === 'review' ? step.challenge ? 'Confirmation' : 'Review payment' :
    step.kind === 'edit' ? step.saved ? 'Saved draft' : 'New payment' : 'Payment';
  return (
    <SafeAreaView style={styles.screen}>
      <ScrollView ref={scroll} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
        <View style={styles.row}>
          <Text style={styles.demo}>Demo · Simulated funds</Text>
          {step.kind !== 'result' && step.kind !== 'review' && action('Close', async () => onClose())}
        </View>
        {step.kind !== 'result' && <Text accessibilityRole="header" style={styles.title}>{title}</Text>}
        {busy && <ActivityIndicator accessibilityLabel="Working" color={colors.accent} />}
        {!!error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
        {step.kind === 'opening' && !busy && !!error && action('Try again', open)}
        {step.kind === 'start' && !busy && (
          <View style={styles.group}>
            <Text style={styles.text}>Draft status unknown. Check the original request or retry it with the same ID.</Text>
            {action('Check status', () => start(step.requestId, 'lookup'))}
            {action('Retry same request', () => start(step.requestId, 'retry'))}
          </View>
        )}
        {step.kind === 'edit' && <PaymentForm token={token} draftId={step.draftId} saved={step.saved} visible={visible}
          scheduleEnabled={scheduleEnabled} initialDate={step.initialDate} busy={busy} run={run} onPicking={onPicking}
          onSave={(fields, timing) => run(() => save(fields, timing))} onCancel={() => run(cancelDraft)} />}
        {step.kind === 'review' && <PaymentReview quote={step.quote} challenge={step.challenge} busy={busy}
          onContinue={() => run(async () => setStep({ ...step, challenge: await api.issueCode(token, step.quote) }))}
          onConfirm={code => { if (step.challenge) run(() => confirm(step.challenge!, code)); }}
          onBack={() => run(back)} />}
        {step.kind === 'unknown' && (
          <View style={styles.group}>
            <Text style={styles.text}>{busy ? 'Checking status…' : 'Status unknown'}</Text>
            {!busy && action('Check status', () => status(step.paymentId))}
          </View>
        )}
        {step.kind === 'result' && outcome(step.result)}
        {step.kind === 'closed' && <Text style={styles.text}>{step.message}</Text>}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl, gap: space.sm },
  row: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', minHeight: 44 },
  group: { gap: space.md },
  demo: { color: colors.green, fontSize: 14, fontWeight: '600' },
  title: { fontSize: 24, fontWeight: '700', color: colors.ink },
  text: { color: colors.ink, fontSize: 16, lineHeight: 23 },
  error: { color: colors.error, fontSize: 15 },
  action: { minHeight: 44, justifyContent: 'center', alignItems: 'center', paddingHorizontal: space.sm },
  link: { color: colors.accent, fontSize: 16, fontWeight: '600' },
  dim: { opacity: 0.6 },
});
