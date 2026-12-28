import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, AppState, Pressable, StyleSheet, Text } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { ApiError, getDashboard, getSession, signIn, signOut, type Credentials } from '../src/api';
import { Home } from '../src/Home';
import { SignIn } from '../src/SignIn';
import { colors, space } from '../src/theme';

const sessionKey = ['session'] as const;
const dashboardKey = ['dashboard'] as const;

function Notice({ message, retry, logout }: {
  message: string;
  retry?: () => void;
  logout?: () => void;
}) {
  return (
    <SafeAreaView style={styles.notice}>
      <Text style={styles.brand}>Clara</Text>
      <Text accessibilityLiveRegion="polite" style={styles.message}>{message}</Text>
      {retry ? (
        <Pressable accessibilityRole="button" style={styles.button} onPress={retry}>
          <Text style={styles.action}>Try again</Text>
        </Pressable>
      ) : !logout && <ActivityIndicator color={colors.accent} />}
      {logout && (
        <Pressable accessibilityRole="button" style={styles.button} onPress={logout}>
          <Text style={styles.action}>Sign out</Text>
        </Pressable>
      )}
      <Text style={styles.message}>Demo · Simulated funds</Text>
    </SafeAreaView>
  );
}

export default function Workspace() {
  const cache = useQueryClient();
  const [active, setActive] = useState(AppState.currentState !== 'background');
  const [busy, setBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [expected, setExpected] = useState<Pick<Credentials, 'role' | 'email'> | null>(null);
  const [leaving, setLeaving] = useState(false);
  const changingSession = useRef(false);
  const session = useQuery({
    queryKey: sessionKey,
    queryFn: ({ signal }) => getSession(signal),
    staleTime: Infinity,
  });
  const current = session.data;
  const user = current?.user;
  const mismatch = !!(user && expected && (user.role !== expected.role || user.email !== expected.email));
  const dashboard = useQuery({
    queryKey: [...dashboardKey, user?.user_id, user?.role],
    queryFn: current?.user ? ({ signal }) => getDashboard(current.csrf_token, signal) : skipToken,
    enabled: !!user && !mismatch && active && !leaving && !session.isFetching && !session.isError,
  });

  useEffect(() => {
    const events = AppState.addEventListener('change', state => {
      const foreground = state === 'active';
      setActive(foreground);
      if (!foreground) {
        cache.removeQueries({ queryKey: dashboardKey });
      } else if (!changingSession.current) {
        void cache.invalidateQueries({ queryKey: sessionKey });
      }
    });
    return () => events.remove();
  }, [cache]);

  async function authenticate(credentials?: Credentials) {
    if (!current || changingSession.current) return;
    changingSession.current = true;
    setBusy(true);
    setLoginError(null);
    try {
      if (credentials) {
        setLeaving(false);
        setExpected({ role: credentials.role, email: credentials.email.trim() });
        const signedIn = await signIn(current.csrf_token, credentials);
        cache.setQueryData(sessionKey, signedIn);
      } else {
        // Hide financial data immediately, even if the sign-out response is lost.
        setLeaving(true);
        cache.removeQueries({ queryKey: dashboardKey });
        await signOut(current.csrf_token);
        const result = await session.refetch();
        if (!result.isError && result.data?.user === null) setLeaving(false);
      }
    } catch (error) {
      if (credentials && error instanceof ApiError && error.status === 401) {
        setLoginError('Check the role, email and password, then try again.');
      } else {
        // Read the result of a possibly committed request. Never replay a login or logout.
        const result = await session.refetch();
        if (!result.isError && result.data?.user === null) {
          if (credentials) setLoginError('Sign-in interrupted. Check the demo connection and try again.');
          else setLeaving(false);
        }
      }
    } finally {
      changingSession.current = false;
      setBusy(false);
    }
  }

  async function retryAccount() {
    const result = await session.refetch();
    const actor = result.data?.user;
    if (!result.isError && actor && actor.user_id === user?.user_id &&
        actor.role === user.role && actor.email === user.email && !changingSession.current) {
      // React may batch the revalidation notifications, so don't rely on enabled toggling.
      await cache.invalidateQueries({ queryKey: dashboardKey }, { cancelRefetch: false });
    }
  }

  const logout = () => void authenticate();
  if (!active) return <Notice message="Demo paused" />;
  if (leaving && user) {
    return busy ? <Notice message="Signing out…" /> : (
      <Notice message="Sign-out not confirmed. Reconnect to finish signing out." retry={logout} />
    );
  }
  if (session.isFetching) return <Notice message="Checking your session…" />;
  if (!current || session.isError) {
    return <Notice message="Cannot reach the local demo. Check that the mobile API is running." retry={() => void session.refetch()} />;
  }
  if (current.user === null) {
    return <SignIn presets={current.presets} onSubmit={authenticate} busy={busy} error={loginError} />;
  }
  if (mismatch) {
    return <Notice message="The active account does not match your selection. Sign out to continue."
      logout={logout} />;
  }
  if (dashboard.isError) {
    const expired = dashboard.error instanceof ApiError && [401, 403].includes(dashboard.error.status);
    return <Notice message={expired ? 'Your session changed. Check access again.' : 'Account data is unavailable. Check the demo connection.'}
      retry={retryAccount} logout={logout} />;
  }
  if (!dashboard.data) return <Notice message="Loading account…" />;
  return <Home user={current.user} data={dashboard.data} refreshing={dashboard.isFetching}
    onRefresh={() => void dashboard.refetch()} onLogout={logout} />;
}

const styles = StyleSheet.create({
  notice: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.lg, gap: space.md, backgroundColor: colors.paper },
  brand: { color: colors.navy, fontSize: 28, fontWeight: '800', letterSpacing: -1 },
  message: { color: colors.muted, textAlign: 'center', fontSize: 16 },
  action: { color: colors.accent, fontSize: 16, fontWeight: '600' },
  button: { minHeight: 44, justifyContent: 'center', paddingHorizontal: space.md },
});
