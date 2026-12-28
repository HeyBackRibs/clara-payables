import { randomUUID } from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import { useLayoutEffect, useRef, useState } from 'react';
import { AppState, Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { ApiError, fundAccount, getFundingReceipt, isRequestId, origin, type User } from './api';
import { colors, space } from './theme';

type Props = {
  user: User;
  workspaceId: string;
  token: string;
  refreshing: boolean;
  onFunded: () => Promise<void>;
  onAccessDenied: () => void;
};
type Action = 'check' | 'fund' | 'retry' | 'done';
type Status = 'checking' | 'ready' | 'sending' | 'unknown' | 'storage' | 'confirmed' | 'cleanup' | 'denied';
type Outcome = { token: string; result: 'denied' | 'funded' } | void;

// A returning screen must wait for the old screen's storage and network calls.
const inFlight = new Map<string, Promise<Outcome>>();
const store = Platform.OS === 'web' ? {
  getItemAsync: async (key: string) => sessionStorage.getItem(key),
  setItemAsync: async (key: string, id: string) => sessionStorage.setItem(key, id),
  deleteItemAsync: async (key: string) => sessionStorage.removeItem(key),
} : SecureStore;

function keyPart(value: string) {
  return value.replace(/[^a-zA-Z0-9-]/g, char => `_${char.charCodeAt(0).toString(16)}_`);
}

export function Funding({ user, workspaceId, token, refreshing, onFunded, onAccessDenied }: Props) {
  const key = `fund.${keyPart(origin)}.${workspaceId}.${keyPart(user.user_id)}`;
  const [status, setStatus] = useState<Status>('checking');
  const start = useRef<(action: Action) => void>(null);
  const callbacks = useRef({ onFunded, onAccessDenied });
  useLayoutEffect(() => { callbacks.current = { onFunded, onAccessDenied }; }, [onFunded, onAccessDenied]);

  useLayoutEffect(() => {
    let mounted = true;
    let pendingId: string | null = null;
    const active = () => mounted && AppState.currentState === 'active';

    async function operate(action: Action, alreadyNotified: boolean): Promise<Outcome> {
      const notify = callbacks.current;
      let id = await store.getItemAsync(key);
      if (!active()) return;
      if (action === 'done') {
        if (id !== null) {
          if (id !== pendingId) throw new Error('Stored funding request changed');
          await store.deleteItemAsync(key);
        }
        pendingId = null;
        if (active()) setStatus('ready');
        return;
      }
      if ((pendingId !== null && id !== pendingId) || (id !== null && !isRequestId(id))) {
        throw new Error('Invalid stored funding request');
      }
      if (id === null && action !== 'fund') {
        setStatus('ready');
        return;
      }
      let post = id === null || (action === 'retry' && id === pendingId);
      if (id === null) {
        id = randomUUID().toLowerCase();
        if (!isRequestId(id)) throw new Error('Invalid funding request ID');
        await store.setItemAsync(key, id);
        if (!active()) return;
      }
      pendingId = id;
      // Only an ambiguous POST falls through to a receipt lookup, never a second POST.
      while (true) {
        try {
          if (post) await fundAccount(token, id);
          else await getFundingReceipt(id);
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
      if (!alreadyNotified) await notify.onFunded();
      if (active()) setStatus('confirmed');
      return { token, result: 'funded' };
    }

    function run(action: Action, previous?: Outcome) {
      if (!active() || inFlight.has(key)) return;
      const result = previous?.token === token ? previous.result : undefined;
      if (result === 'denied') {
        setStatus('denied');
        return;
      }
      setStatus(action === 'check' || action === 'done' ? 'checking' : 'sending');
      const work = operate(action, result === 'funded').catch(() => {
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
  }, [key, token]);

  function button(label: string, action: Action) {
    return (
      <Pressable accessibilityRole="button" disabled={status === 'sending'} onPress={() => start.current?.(action)}
        style={({ pressed }) => [styles.button, pressed && styles.pressed]}>
        <Text style={styles.label}>{label}</Text>
      </Pressable>
    );
  }

  if (status === 'denied' || refreshing) return null;
  return (
    <View style={styles.group}>
      {status !== 'ready' && status !== 'sending' && (
        <Text accessibilityRole="alert" accessibilityLiveRegion="polite"
          style={[styles.message, status === 'confirmed' && styles.success]}>
          {status === 'checking' && 'Checking status…'}
          {status === 'unknown' && 'Status unknown. Check again or retry the same request.'}
          {status === 'storage' && 'Funding paused. Cannot access the saved request.'}
          {status === 'confirmed' && 'Account funded.'}
          {status === 'cleanup' && 'Account funded. Could not clear the saved request.'}
        </Text>
      )}
      {status === 'ready' && button('Fund account', 'fund')}
      {status === 'confirmed' && button('Done', 'done')}
      {status === 'sending' && button('Funding account…', 'fund')}
      {status === 'unknown' && button('Check status', 'check')}
      {status === 'unknown' && button('Retry same request', 'retry')}
      {status === 'storage' && button('Try again', 'check')}
      {status === 'cleanup' && button('Try again', 'done')}
    </View>
  );
}

const styles = StyleSheet.create({
  group: { marginTop: space.md, gap: space.sm },
  message: { color: colors.muted, fontSize: 15 },
  success: { color: colors.green, fontWeight: '600' },
  button: { minHeight: 48, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.accent,
    borderRadius: 12, paddingHorizontal: space.md, paddingVertical: space.sm },
  pressed: { backgroundColor: colors.pressed },
  label: { color: colors.white, fontSize: 16, fontWeight: '600', textAlign: 'center' },
});
