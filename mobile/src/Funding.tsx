import { randomUUID } from 'expo-crypto';
import * as SecureStore from 'expo-secure-store';
import { useLayoutEffect, useRef, useState } from 'react';
import { AppState, Platform, Pressable, StyleSheet, Text, View } from 'react-native';

import { fundAccount, getFundingReceipt, isRequestId, origin, type User } from './api';
import { colors, space } from './theme';

type Props = { user: User; workspaceId: string; token: string; onFunded: () => void };
type Action = 'check' | 'fund' | 'retry';
type Status = 'checking' | 'ready' | 'sending' | 'unknown' | 'storage' | 'confirmed' | 'cleanup';

// A returning screen must wait for the old screen's storage and network calls.
const inFlight = new Map<string, Promise<void>>();
const store = Platform.OS === 'web' ? {
  getItemAsync: async (key: string) => sessionStorage.getItem(key),
  setItemAsync: async (key: string, id: string) => sessionStorage.setItem(key, id),
  deleteItemAsync: async (key: string) => sessionStorage.removeItem(key),
} : SecureStore;

function keyPart(value: string) {
  return value.replace(/[^a-zA-Z0-9-]/g, char => `_${char.charCodeAt(0).toString(16)}_`);
}

export function Funding({ user, workspaceId, token, onFunded }: Props) {
  const key = `fund.${keyPart(origin)}.${workspaceId}.${keyPart(user.user_id)}`;
  const [status, setStatus] = useState<Status>('checking');
  const start = useRef<(action: Action) => void>(null);
  const refresh = useRef(onFunded);
  useLayoutEffect(() => { refresh.current = onFunded; }, [onFunded]);

  useLayoutEffect(() => {
    let mounted = true;
    let pendingId: string | null = null;
    const active = () => mounted && AppState.currentState === 'active';

    async function operate(action: Action) {
      let id = await store.getItemAsync(key);
      if (!active()) return;
      if ((pendingId !== null && id !== pendingId) || (id !== null && !isRequestId(id))) {
        throw new Error('Invalid stored funding request');
      }
      if (id === null && action !== 'fund') {
        setStatus('ready');
        return;
      }
      const send = id === null || (action === 'retry' && id === pendingId);
      if (id === null) {
        id = randomUUID().toLowerCase();
        if (!isRequestId(id)) throw new Error('Invalid funding request ID');
        await store.setItemAsync(key, id);
        if (!active()) return;
      }
      pendingId = id;
      if (send) {
        try {
          await fundAccount(token, id);
        } catch {
          if (!active()) return;
          setStatus('checking');
          return check(id);
        }
        return confirm();
      }
      await check(id);
    }

    async function check(id: string) {
      try {
        await getFundingReceipt(id);
      } catch {
        // Even a missing receipt can race a commit.
        if (active()) setStatus('unknown');
        return;
      }
      await confirm();
    }

    async function confirm() {
      if (!active()) return;
      try {
        await store.deleteItemAsync(key);
        pendingId = null;
        if (active()) setStatus('confirmed');
      } catch {
        if (active()) setStatus('cleanup');
      }
      if (active()) refresh.current();
    }

    function run(action: Action) {
      if (!active() || inFlight.has(key)) return;
      setStatus(action === 'check' ? 'checking' : 'sending');
      const work = operate(action).catch(() => {
        if (active()) setStatus('storage');
      }).finally(() => { inFlight.delete(key); });
      inFlight.set(key, work);
    }

    start.current = run;
    setStatus('checking');
    const previous = inFlight.get(key);
    if (previous) void previous.then(() => run('check'));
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
      {(status === 'ready' || status === 'confirmed') && button('Fund account', 'fund')}
      {status === 'sending' && button('Funding account…', 'fund')}
      {status === 'unknown' && button('Check status', 'check')}
      {status === 'unknown' && button('Retry same request', 'retry')}
      {(status === 'storage' || status === 'cleanup') && button('Try again', 'check')}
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
