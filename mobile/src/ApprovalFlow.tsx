import { useLayoutEffect, useRef, useState } from 'react';
import { ActivityIndicator, AppState, BackHandler, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import * as api from './api';
import { ApprovalReview } from './ApprovalReview';
import { CodeInput } from './PaymentReview';
import { pendingKey, store } from './pending';
import { brl, colors, space } from './theme';

type Props = {
  target: api.ApprovalRef; workspaceId: string; token: string; user: api.User;
  onAccessDenied: () => void; onClose: () => void;
  onRetry: (review: { week_start: string; batch_id: string }) => void;
};
type Step = { kind: 'review' } | { kind: 'confirm'; challenge: api.ApprovalCode } |
  { kind: 'reject'; reason?: api.RejectReason } | { kind: 'cancel' };
const reasons = [['INCORRECT_AMOUNT', 'Incorrect amount'], ['WRONG_PAYEE', 'Wrong payee'],
  ['DUPLICATE', 'Duplicate'], ['OTHER', 'Other']] as const;

// A resumed screen must not race the previous screen's save, decision or acknowledgment.
const inFlight = new Map<string, Promise<void>>();

function decisionKey(user: api.User, workspaceId: string) {
  return pendingKey(user.role === 'operator' ? 'batch' : 'decision', workspaceId, user.user_id);
}

function submission(saved: string) {
  // Earlier drafts persisted the batch ID alone, never the code or its challenge ID.
  const previous = /^batch:([\w-][\w.:-]*)$/.exec(saved);
  if (previous) return { id: previous[1], challenge_id: null };
  const value: unknown = JSON.parse(saved);
  if (!value || typeof value !== 'object' || !('id' in value) || !('challenge_id' in value) ||
      typeof value.id !== 'string' || typeof value.challenge_id !== 'string' ||
      !/^[\w-][\w.:-]*$/.test(value.id) || !/^[\w-][\w.:-]*$/.test(value.challenge_id)) {
    throw new TypeError('Invalid saved submission');
  }
  return { id: value.id, challenge_id: value.challenge_id };
}

async function withRecovery<T extends api.Inbox | api.WeeklyData>(user: api.User, read: () => Promise<T>) {
  async function verified() {
    const data = await read();
    const matches = 'signer_user_id' in data
      ? user.role === 'approver' && data.signer_user_id === user.user_id && data.signer_email === user.email
      : data.viewer_role === user.role && data.viewer_user_id === user.user_id && data.viewer_email === user.email;
    if (!matches) throw new api.ApiError(403);
    return data;
  }
  let data = await verified();
  const key = decisionKey(user, data.workspace_id);
  const pending = inFlight.get(key);
  if (pending) {
    await pending;
    data = await verified();
    if (key !== decisionKey(user, data.workspace_id)) throw new api.ApiError(403);
  }
  const saved = await store.getItemAsync(key);
  let recovery: api.ApprovalRef | null = null;
  if (saved && user.role === 'operator') {
    recovery = { kind: 'batch', id: submission(saved).id };
  } else if (saved) {
    const match = /^(batch|payment):([\w-][\w.:-]*)$/.exec(saved);
    if (!match) throw new TypeError('Invalid saved decision');
    recovery = { kind: match[1] === 'payment' ? 'payment' : 'batch', id: match[2] };
  }
  return { data, recovery };
}

export function loadTasks(user: api.User, signal: AbortSignal) {
  return withRecovery(user, () => api.getApprovals(signal));
}

export function loadWeekly(user: api.User, day: string | undefined, signal: AbortSignal) {
  return withRecovery(user, () => api.getWeekly(day, signal));
}

function denied(problem: unknown) {
  return problem instanceof api.ApiError && [401, 403].includes(problem.status);
}

function decisionSummary(detail: api.ApprovalDetail, cancel: boolean) {
  const retries = cancel && detail.status === 'PROCESSING';
  let count = detail.items.length;
  let total = detail.total_centavos;
  if (retries) {
    count = 0;
    let cents = BigInt(0);
    for (const item of detail.items) {
      if (item.status !== 'RETRY_SCHEDULED') continue;
      count++;
      cents += BigInt(item.amount_centavos);
    }
    total = cents.toString();
  }
  return <>
    <Text style={styles.body}>{detail.kind === 'batch'
      ? `${retries ? 'Pending noon retries' : 'Entire batch'} · ${count} boleto${count === 1 ? '' : 's'}`
      : detail.items[0].payee_name}</Text>
    <Text style={styles.title}>{brl(total)}</Text>
  </>;
}

export function ApprovalFlow({ target, workspaceId, user, token, onAccessDenied, onClose, onRetry }: Props) {
  const operator = user.role === 'operator';
  const key = decisionKey(user, workspaceId);
  const reference = `${target.kind}:${target.id}`;
  // A lost submission must never prevent stopping a different scheduled batch.
  const cancelKey = pendingKey('cancel', workspaceId, user.user_id, target.id);
  const [detail, setDetail] = useState<api.ApprovalDetail | null>(null);
  const [step, setStep] = useState<Step>({ kind: 'review' });
  const [busy, setBusy] = useState(true);
  const [unresolved, setUnresolved] = useState(false);
  const [submitted, setSubmitted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(false);
  const active = () => mounted.current && AppState.currentState === 'active';

  function run(work: () => Promise<void>) {
    if (!active() || inFlight.has(key)) return;
    setBusy(true);
    setError(null);
    const task = work().catch(problem => {
      if (denied(problem)) onAccessDenied();
      else if (active()) setError(problem instanceof api.ApiError ? problem.message : 'Could not verify the request. Check your connection and try again.');
    }).finally(() => {
      inFlight.delete(key);
      if (mounted.current) setBusy(false);
    });
    inFlight.set(key, task);
  }

  useLayoutEffect(() => {
    mounted.current = true;
    void (inFlight.get(key) ?? Promise.resolve()).then(() => run(reload));
    return () => { mounted.current = false; };
  }, []);

  function matches(saved: string | null, storageKey: string) {
    if (!saved) return false;
    return operator && storageKey === key ? submission(saved).id === target.id : saved === reference;
  }

  async function forgetMatching(storageKey = key) {
    if (matches(await store.getItemAsync(storageKey), storageKey)) await store.deleteItemAsync(storageKey);
  }

  async function acknowledge() {
    await forgetMatching();
    if (operator && !unresolved) await forgetMatching(cancelKey);
  }

  async function reload(abandoned?: string) {
    setStep({ kind: 'review' });
    setDetail(null);
    try {
      const fresh = await api.getApproval(target);
      const expected = operator ? fresh.requester_email : fresh.approver_email;
      if (fresh.viewer_role !== user.role || fresh.viewer_user_id !== user.user_id ||
          fresh.viewer_email !== user.email || expected !== user.email) throw new api.ApiError(403);
      if (abandoned && fresh.status === 'DRAFT' && active()) {
        if (!submission(abandoned).challenge_id && fresh.submission_code_active !== false) {
          setError('A submission code is still active. Wait for it to expire, then abandon again.');
        } else {
          if (await store.getItemAsync(key) !== abandoned) throw new TypeError('Submission changed');
          await store.deleteItemAsync(key);
          if (active()) onClose();
          return;
        }
      }
      const cancelable = operator && (['PENDING_APPROVAL', 'SCHEDULED'].includes(fresh.status) ||
        fresh.items.some(item => item.status === 'RETRY_SCHEDULED'));
      const undecided = fresh.status === (operator ? 'DRAFT' : 'PENDING_APPROVAL');
      const cancelPending = cancelable && await store.getItemAsync(cancelKey) === reference;
      const saved = (undecided || cancelPending) && matches(await store.getItemAsync(key), key);
      if (active()) {
        setUnresolved(cancelPending || (undecided && saved));
        setSubmitted(cancelPending && saved);
        setDetail(fresh);
      }
    } catch (problem) {
      // Only an approver can be reassigned; never discard the requester's pending confirmation here.
      if (!operator && problem instanceof api.ApiError && problem.status === 403 && problem.code === 'FORBIDDEN') {
        onAccessDenied();
        // A different browser session can also receive 403 for the original signer's target.
        const session = await api.getSession(new AbortController().signal);
        if (session.csrf_token === token && session.user?.user_id === user.user_id && session.user.email === user.email) {
          await acknowledge();
        }
        return;
      }
      throw problem;
    }
  }

  async function abandon() {
    const saved = await store.getItemAsync(key);
    if (!active() || !operator || detail?.status !== 'DRAFT' || !saved) return;
    const original = submission(saved);
    if (original.id !== target.id) throw new TypeError('Submission changed');
    // This locks the same batch as confirm. Never forget a code that could still win.
    if (original.challenge_id) await api.invalidateApproval(token, target, original.challenge_id);
    if (active()) await reload(saved);
  }

  async function issue() {
    if (!detail) return;
    try {
      const challenge = await api.requestApprovalCode(token, detail);
      if (active()) setStep({ kind: 'confirm', challenge });
    } catch (problem) {
      if (active() && !denied(problem)) await reload();
      throw problem;
    }
  }

  async function decide(send: () => Promise<void>) {
    const storageKey = step.kind === 'cancel' ? cancelKey : key;
    const saved = await store.getItemAsync(storageKey);
    if (saved && !matches(saved, storageKey)) {
      setError(operator ? 'Use Recover submission in Weekly before deciding another batch.'
        : 'Use Recover decision in Tasks before deciding another request.');
      return;
    }
    if (!active()) return;
    if (operator && step.kind === 'confirm') {
      if (saved) throw new Error('Recover the previous submission first.');
      await store.setItemAsync(key, JSON.stringify({ id: target.id, challenge_id: step.challenge.challenge_id }));
    } else if (!saved) await store.setItemAsync(storageKey, reference);
    if (!active()) {
      if (!saved) await forgetMatching(storageKey);
      return;
    }
    try {
      await send();
    } catch (problem) {
      if (denied(problem)) {
        onAccessDenied();
        if (!saved && problem instanceof api.ApiError && problem.code === 'DECISION_NOT_STARTED') await forgetMatching(storageKey);
        return;
      }
      if (problem instanceof api.ApiError && problem.code && [400, 404, 409, 423].includes(problem.status)) {
        // Only a definitive denial of this attempt can release its own reference.
        if (!saved) await forgetMatching(storageKey);
        if (problem.code === 'INVALID_OTP') throw problem;
        setError(problem.message);
      }
    }
    // Only a fresh read establishes the result, including after a lost response.
    if (active()) await reload();
  }

  async function retry() {
    if (!operator || !detail?.can_retry || !detail.week_start) return;
    const review = await api.retryBatch(token, target.id);
    if (review.week_start !== detail.week_start) throw new TypeError('Unexpected retry week');
    if (!active()) return;
    // The destination waits for this in-flight acknowledgment, even across backgrounding.
    onRetry(review);
    if (!unresolved) await acknowledge();
  }

  async function check() {
    if (detail && ['PROCESSING', 'PAID', 'SETTLED', 'PARTIALLY_SETTLED'].includes(detail.status)) {
      setDetail(null);
      await api.reconcileApproval(token, target);
    }
    if (active()) await reload();
  }

  async function back() {
    if (step.kind === 'confirm') {
      setStep({ kind: 'review' });
      setDetail(null);
      await api.invalidateApproval(token, target, step.challenge.challenge_id);
    }
    if (active()) await reload();
  }

  useLayoutEffect(() => {
    if (step.kind === 'review') return;
    const listener = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!busy) run(back);
      return true;
    });
    return () => listener.remove();
  }, [step, busy]);

  function button(label: string, work: () => Promise<void>, disabled = false) {
    return (
      <Pressable accessibilityRole="button" onPress={() => run(work)} disabled={busy || disabled}
        style={({ pressed }) => [styles.button, (pressed || busy || disabled) && styles.dim]}>
        <Text style={styles.action}>{label}</Text>
      </Pressable>
    );
  }

  const done = detail && (!unresolved || submitted) && detail.status !== (operator ? 'DRAFT' : 'PENDING_APPROVAL');
  const manual = operator && detail?.approval_rule === 'one_approver';
  return (
    <SafeAreaView style={styles.screen}>
      <View style={styles.header}>
        <Text style={styles.demo}>Demo · Simulated funds</Text>
        {step.kind !== 'review' ? button('Back to review', back) : button(done ? 'Done' : 'Close', async () => {
          try {
            // A pending read can overtake a disconnected decision before it acquires the lock.
            if (done) await acknowledge();
          } finally {
            if (active()) onClose();
          }
        })}
      </View>
      {!detail ? (
        <View style={styles.group}>
          <Text accessibilityLiveRegion="polite" style={styles.title}>{busy ? 'Checking status…' : 'Status unknown'}</Text>
          {busy && <ActivityIndicator color={colors.accent} />}
          {error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
          {!busy && button('Check status', reload)}
        </View>
      ) : step.kind === 'review' ? (
        <ApprovalReview detail={detail} busy={busy}
          error={error ?? (submitted ? 'Decision not confirmed. Done acknowledges submission only. Check cancellation in Payments.'
            : unresolved ? 'Decision not confirmed. Check status before deciding again. Closing keeps this request in recovery.' : null)}
          onApprove={() => run(issue)}
          onAbandon={operator && unresolved && detail.status === 'DRAFT' ? () => run(abandon) : undefined}
          onCancel={() => { setError(null); setStep({ kind: 'cancel' }); }}
          onRetry={() => run(retry)}
          onReject={() => { setError(null); setStep({ kind: 'reject' }); }} onCheck={() => run(check)} />
      ) : (
        <ScrollView contentContainerStyle={styles.group} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
          <Text accessibilityRole="header" style={styles.title}>{step.kind === 'cancel' ? 'Cancel request' :
            step.kind === 'reject' ? 'Reject request' : operator ? 'Confirm submission' : 'Confirm approval'}</Text>
          <Text style={styles.body}>{detail.kind === 'batch' ? 'Batch' : 'Payment'} ID: {detail.id}</Text>
          {decisionSummary(detail, step.kind === 'cancel')}
          <Text style={styles.body}>Effective date: {detail.effective_settlement_date.split('-').reverse().join('/')}</Text>
          {error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
          {step.kind === 'confirm' ? <>
            {manual && <Text style={styles.body}>Submit to {detail.approver_email} for approval. No funds will be reserved.</Text>}
            <Text style={styles.body}>{!detail.execution_enabled ? 'Execution is paused. Confirm to approve without sending money.' :
              detail.is_scheduled ? `${manual ? 'If approved, release' : 'Schedule'} at 08:00 São Paulo time. No funds are reserved now. One retry per boleto at 12:00 that day is allowed only for a confirmed internal provider error and unchanged terms.` :
                manual ? 'Only the designated approver can release this batch.' : 'Confirm to pay now using simulated funds.'}</Text>
            <CodeInput key={step.challenge.challenge_id} terms={step.challenge} busy={busy}
              onConfirm={code => run(() => decide(() => api.confirmApproval(token, target, step.challenge.challenge_id, code,
                operator ? 'submit' : 'approve')))} />
          </> : step.kind === 'cancel' ? <>
            <Text style={styles.body}>{detail.status === 'PROCESSING'
              ? 'Cancel all pending noon retries? Other payments will not change.'
              : 'Cancel the entire batch? A new review will be required to pay these boletos.'}</Text>
            {button('Confirm cancellation', () => decide(() => api.cancelBatch(token, detail)))}
          </> : <>
            <Text style={styles.body}>Choose a reason. Rejection ends this request without a debit.</Text>
            {reasons.map(([reason, label]) => (
              <Pressable key={reason} accessibilityRole="radio" accessibilityState={{ checked: reason === step.reason }}
                disabled={busy} onPress={() => setStep({ kind: 'reject', reason })}
                style={[styles.choice, reason === step.reason && styles.selected]}>
                <Text style={styles.body}>{label}</Text>
              </Pressable>
            ))}
            {button('Confirm rejection', async () => {
              const reason = step.reason;
              if (reason) await decide(() => api.rejectApproval(token, target, reason));
            }, !step.reason)}
          </>}
        </ScrollView>
      )}
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  header: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', paddingHorizontal: space.md, width: '100%', maxWidth: 600, alignSelf: 'center' },
  group: { gap: space.md, width: '100%', maxWidth: 600, alignSelf: 'center', padding: space.md },
  demo: { color: colors.muted, fontSize: 14 },
  title: { fontSize: 24, fontWeight: '700', color: colors.ink },
  body: { fontSize: 16, color: colors.ink, lineHeight: 22 },
  button: { minHeight: 48, minWidth: 48, justifyContent: 'center', alignItems: 'center' },
  action: { fontSize: 16, fontWeight: '600', color: colors.accent },
  dim: { opacity: 0.5 },
  choice: { minHeight: 48, justifyContent: 'center', borderWidth: 1, borderColor: colors.border, borderRadius: 10, paddingHorizontal: space.md },
  selected: { borderColor: colors.accent, backgroundColor: colors.blueWash, borderWidth: 2 },
  error: { color: colors.error, fontSize: 15 },
});
