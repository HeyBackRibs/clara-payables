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
};
type Step = { kind: 'review' } | { kind: 'confirm'; challenge: api.ApprovalCode } |
  { kind: 'reject'; reason?: api.RejectReason };
const reasons = [['INCORRECT_AMOUNT', 'Incorrect amount'], ['WRONG_PAYEE', 'Wrong payee'],
  ['DUPLICATE', 'Duplicate'], ['OTHER', 'Other']] as const;

// A resumed screen must not race the previous screen's save, decision or acknowledgment.
const inFlight = new Map<string, Promise<void>>();

export async function loadTasks(user: api.User, signal: AbortSignal): Promise<{
  data: api.Inbox; recovery: api.ApprovalRef | null;
}> {
  const data = await api.getApprovals(signal);
  if (data.signer_user_id !== user.user_id || data.signer_email !== user.email) throw new api.ApiError(403);
  const key = pendingKey('decision', data.workspace_id, user.user_id);
  const pending = inFlight.get(key);
  if (pending) {
    await pending;
    return loadTasks(user, signal);
  }
  const saved = await store.getItemAsync(key);
  let recovery: api.ApprovalRef | null = null;
  if (saved) {
    const match = /^(batch|payment):([\w-][\w.:-]*)$/.exec(saved);
    if (!match) throw new TypeError('Invalid saved decision');
    recovery = { kind: match[1] === 'batch' ? 'batch' : 'payment', id: match[2] };
  }
  return { data, recovery };
}

function denied(problem: unknown) {
  return problem instanceof api.ApiError && [401, 403].includes(problem.status);
}

export function ApprovalFlow({ target, workspaceId, user, token, onAccessDenied, onClose }: Props) {
  const key = pendingKey('decision', workspaceId, user.user_id);
  const reference = `${target.kind}:${target.id}`;
  const [detail, setDetail] = useState<api.ApprovalDetail | null>(null);
  const [step, setStep] = useState<Step>({ kind: 'review' });
  const [busy, setBusy] = useState(true);
  const [unresolved, setUnresolved] = useState(false);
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

  async function forgetMatching() {
    if (await store.getItemAsync(key) === reference) await store.deleteItemAsync(key);
  }

  async function reload() {
    setStep({ kind: 'review' });
    setDetail(null);
    try {
      const fresh = await api.getApproval(target);
      if (fresh.viewer_role !== 'approver' || fresh.viewer_user_id !== user.user_id ||
          fresh.viewer_email !== user.email || fresh.approver_email !== user.email) throw new api.ApiError(403);
      const uncertain = fresh.status === 'PENDING_APPROVAL' && await store.getItemAsync(key) === reference;
      if (active()) {
        setUnresolved(uncertain);
        setDetail(fresh);
      }
    } catch (problem) {
      // A reassigned request can no longer be recovered by the former signer.
      if (problem instanceof api.ApiError && problem.status === 403 && problem.code === 'FORBIDDEN') {
        onAccessDenied();
        // A different browser session can also receive 403 for the original signer's target.
        const session = await api.getSession(new AbortController().signal);
        if (session.csrf_token === token && session.user?.user_id === user.user_id && session.user.email === user.email) {
          await forgetMatching();
        }
        return;
      }
      throw problem;
    }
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
    const saved = await store.getItemAsync(key);
    if (saved && saved !== reference) {
      setError('Use Recover decision in Tasks before deciding another request.');
      return;
    }
    if (!active()) return;
    if (!saved) await store.setItemAsync(key, reference);
    if (!active()) {
      if (!saved) await forgetMatching();
      return;
    }
    try {
      await send();
    } catch (problem) {
      if (denied(problem)) {
        onAccessDenied();
        if (!saved && problem instanceof api.ApiError && problem.code === 'DECISION_NOT_STARTED') await forgetMatching();
        return;
      }
      if (problem instanceof api.ApiError && problem.code && [400, 404, 409, 423].includes(problem.status)) {
        // Only a definitive denial of this attempt can release its own reference.
        if (!saved) await forgetMatching();
        if (problem.code === 'INVALID_OTP') throw problem;
        setError(problem.message);
      }
    }
    // Only a fresh read establishes the result, including after a lost response.
    if (active()) await reload();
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

  return (
    <SafeAreaView style={styles.screen}>
      <View style={styles.header}>
        <Text style={styles.demo}>Demo · Simulated funds</Text>
        {step.kind !== 'review' ? button('Back to review', back) : button(detail && detail.status !== 'PENDING_APPROVAL' ? 'Done' : 'Close', async () => {
          try {
            // A pending read can overtake a disconnected decision before it acquires the lock.
            if (detail && detail.status !== 'PENDING_APPROVAL') await forgetMatching();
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
          error={error ?? (unresolved ? 'Decision not confirmed. Check status before deciding again. Closing keeps this request in recovery.' : null)}
          onApprove={() => run(issue)}
          onReject={() => { setError(null); setStep({ kind: 'reject' }); }} onCheck={() => run(check)} />
      ) : (
        <ScrollView contentContainerStyle={styles.group} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
          <Text accessibilityRole="header" style={styles.title}>{step.kind === 'confirm' ? 'Confirm approval' : 'Reject request'}</Text>
          <Text style={styles.body}>{detail.kind === 'batch' ? 'Batch' : 'Payment'} ID: {detail.id}</Text>
          <Text style={styles.body}>{detail.kind === 'batch' ? `Entire batch · ${detail.items.length} boleto${detail.items.length === 1 ? '' : 's'}` : detail.items[0].payee_name}</Text>
          <Text style={styles.title}>{brl(detail.total_centavos)}</Text>
          <Text style={styles.body}>Effective date: {detail.effective_settlement_date.split('-').reverse().join('/')}</Text>
          {error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
          {step.kind === 'confirm' ? <>
            <Text style={styles.body}>{!detail.execution_enabled ? 'Execution is paused. Confirm to approve without sending money.' :
              detail.is_scheduled ? 'Schedule for 08:00 São Paulo time. No funds are reserved now. One retry per boleto at 12:00 that day is allowed only for a confirmed internal provider error and unchanged terms.' :
                'Confirm to pay now using simulated funds.'}</Text>
            <CodeInput key={step.challenge.challenge_id} terms={step.challenge} busy={busy}
              onConfirm={code => run(() => decide(() => api.confirmApproval(token, target, step.challenge.challenge_id, code)))} />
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
