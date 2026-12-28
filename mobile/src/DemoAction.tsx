import { randomUUID } from 'expo-crypto';
import { useLayoutEffect, useRef, useState } from 'react';
import { AppState, Pressable, StyleSheet, Text, View } from 'react-native';

import { ApiError, fundAccount, getFundingReceipt, getIngestReceipt, ingestBills, isRequestId, type User } from './api';
import { pendingKey, store } from './pending';
import { colors, space } from './theme';

type Props = {
  action: 'fund' | 'ingest';
  user: User;
  workspaceId: string;
  token: string;
  refreshing: boolean;
  onApplied: () => Promise<void>;
  onAccessDenied: () => void;
};
type Action = 'check' | 'send' | 'retry' | 'done';
type Status = 'checking' | 'ready' | 'sending' | 'unknown' | 'storage' | 'confirmed' | 'cleanup' | 'denied';
type Outcome = { token: string; result: 'denied' | 'applied' } | void;

// A returning screen must wait for the old screen's storage and network calls.
const inFlight = new Map<string, Promise<Outcome>>();

export function DemoAction({ action: command, user, workspaceId, token, refreshing, onApplied, onAccessDenied }: Props) {
  const key = pendingKey(command, workspaceId, user.user_id);
  const funding = command === 'fund';
  const [status, setStatus] = useState<Status>('checking');
  const start = useRef<(action: Action) => void>(null);
  const callbacks = useRef({ onApplied, onAccessDenied });
  useLayoutEffect(() => { callbacks.current = { onApplied, onAccessDenied }; }, [onApplied, onAccessDenied]);

  useLayoutEffect(() => {
    const send = funding ? fundAccount : ingestBills;
    const getReceipt = funding ? getFundingReceipt : getIngestReceipt;
    let mounted = true;
    let pendingId: string | null = null;
    const active = () => mounted && AppState.currentState === 'active';

    async function operate(action: Action, alreadyNotified: boolean): Promise<Outcome> {
      const notify = callbacks.current;
      let id = await store.getItemAsync(key);
      if (!active()) return;
      if (action === 'done') {
        if (id !== null) {
          if (id !== pendingId) throw new Error('Stored demo request changed');
          await store.deleteItemAsync(key);
        }
        pendingId = null;
        if (active()) setStatus('ready');
        return;
      }
      if ((pendingId !== null && id !== pendingId) || (id !== null && !isRequestId(id))) {
        throw new Error('Invalid stored demo request');
      }
      if (id === null && action !== 'send') {
        setStatus('ready');
        return;
      }
      let post = id === null || (action === 'retry' && id === pendingId);
      if (id === null) {
        id = randomUUID().toLowerCase();
        if (!isRequestId(id)) throw new Error('Invalid demo request ID');
        await store.setItemAsync(key, id);
        if (!active()) return;
      }
      pendingId = id;
      // Only an ambiguous POST falls through to a receipt lookup, never a second POST.
      while (true) {
        try {
          if (post) await send(token, id);
          else await getReceipt(id);
          break;
        } catch (error) {
          if (error instanceof ApiError && [401, 403].includes(error.status)) {
            if (active()) setStatus('denied');
            notify.onAccessDenied();
            return { token, result: 'denied' };
          }
          if (!active()) return;
          if (!post) {
            setStatus('unknown');
            return;
          }
          post = false;
          setStatus('checking');
        }
      }
      if (!alreadyNotified) await notify.onApplied();
      if (active()) setStatus('confirmed');
      return { token, result: 'applied' };
    }

    function run(action: Action, previous?: Outcome) {
      if (!active() || inFlight.has(key)) return;
      const result = previous?.token === token ? previous.result : undefined;
      if (result === 'denied') {
        setStatus('denied');
        return;
      }
      setStatus(action === 'check' || action === 'done' ? 'checking' : 'sending');
      const work = operate(action, result === 'applied').catch(() => {
        if (active()) setStatus(action === 'done' ? 'cleanup' : 'storage');
      }).finally(() => { inFlight.delete(key); });
      inFlight.set(key, work);
    }

    start.current = run;
    setStatus('checking');
    const previous = inFlight.get(key);
    if (previous) void previous.then(outcome => run('check', outcome));
    else run('check');
    return () => { mounted = false; start.current = null; };
  }, [funding, key, token]);

  function button(label: string, action: Action) {
    return (
      <Pressable accessibilityRole="button" disabled={status === 'sending'} onPress={() => start.current?.(action)}
        style={({ pressed }) => [styles.button, pressed && styles.pressed]}>
        <Text style={styles.label}>{label}</Text>
      </Pressable>
    );
  }

  if (status === 'denied' || refreshing) return null;
  const success = funding ? 'Account funded.' : 'Drafts added. Nothing submitted.';
  return (
    <View style={funding ? styles.group : styles.ingest}>
      {status !== 'ready' && status !== 'sending' && (
        <Text accessibilityRole="alert" accessibilityLiveRegion="polite"
          style={[styles.message, status === 'confirmed' && styles.success]}>
          {status === 'checking' && 'Checking status…'}
          {status === 'unknown' && 'Status unknown. Check again or retry the same request.'}
          {status === 'storage' && `${funding ? 'Funding' : 'Auto-ingest'} paused. Cannot access the saved request.`}
          {status === 'confirmed' && success}
          {status === 'cleanup' && `${success} Could not clear the saved request.`}
        </Text>
      )}
      {status === 'ready' && button(funding ? 'Fund account' : 'Auto-ingest', 'send')}
      {status === 'confirmed' && button('Done', 'done')}
      {status === 'sending' && button(funding ? 'Funding account…' : 'Adding drafts…', 'send')}
      {status === 'unknown' && button('Check status', 'check')}
      {status === 'unknown' && button('Retry same request', 'retry')}
      {status === 'storage' && button('Try again', 'check')}
      {status === 'cleanup' && button('Try again', 'done')}
    </View>
  );
}

const styles = StyleSheet.create({
  group: { marginTop: space.md, gap: space.sm },
  ingest: { gap: space.sm },
  message: { color: colors.muted, fontSize: 15 },
  success: { color: colors.green, fontWeight: '600' },
  button: { minHeight: 48, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.accent,
    borderRadius: 12, paddingHorizontal: space.md, paddingVertical: space.sm },
  pressed: { backgroundColor: colors.pressed },
  label: { color: colors.white, fontSize: 16, fontWeight: '600', textAlign: 'center' },
});
