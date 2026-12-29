import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query';
import CalendarDays from 'lucide-react-native/icons/calendar-days';
import ClipboardCheck from 'lucide-react-native/icons/clipboard-check';
import House from 'lucide-react-native/icons/house';
import ReceiptText from 'lucide-react-native/icons/receipt-text';
import Wallet from 'lucide-react-native/icons/wallet';
import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, AppState, Pressable, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { Account } from '../src/Account';
import {
  ApiError, getAccount, getDashboard, getSession, searchPayments, signIn, signOut,
  type ApprovalRef, type Credentials, type PaymentFilters, type Session, type User,
} from '../src/api';
import { ApprovalFlow, loadTasks, loadWeekly } from '../src/ApprovalFlow';
import { Home } from '../src/Home';
import { PaymentFlow, type PaymentTarget } from '../src/PaymentFlow';
import { Payments } from '../src/Payments';
import { SignIn } from '../src/SignIn';
import { Tasks } from '../src/Tasks';
import { Weekly } from '../src/Weekly';
import { colors, space } from '../src/theme';

const sessionKey = ['session'] as const;
const privateKey = ['workspace'] as const;
const tabs = [
  ['Home', House], ['Account', Wallet], ['Payments', ReceiptText], ['Weekly', CalendarDays], ['Tasks', ClipboardCheck],
] as const;
type Tab = typeof tabs[number][0];
const allPayments: PaymentFilters = { tab: 'overview' };

type Identity = Pick<User, 'role' | 'email'> & { user_id?: string };

function matches(expected: Identity, user: User) {
  return expected.role === user.role && expected.email === user.email &&
    (expected.user_id === undefined || expected.user_id === user.user_id);
}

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
  const [active, setActive] = useState(AppState.currentState === 'active');
  const [busy, setBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [expected, setExpected] = useState<Identity | null>(null);
  const [leaving, setLeaving] = useState(false);
  const [accessBlocked, setAccessBlocked] = useState(false);
  const [tab, setTab] = useState<Tab>('Home');
  const [filters, setFilters] = useState(allPayments);
  const [week, setWeek] = useState<{ week_start?: string; batch_id?: string; request_id?: string; recovered?: boolean }>({});
  const [editor, setEditor] = useState<(PaymentTarget & { token: string }) | null>(null);
  const [decision, setDecision] = useState<{ target: ApprovalRef; workspaceId: string; token: string } | null>(null);
  const picking = useRef(false);
  const changingSession = useRef(false);
  const session = useQuery({
    queryKey: sessionKey,
    queryFn: ({ signal }) => getSession(signal),
    // After a denial only an explicit access check should resume the workspace.
    enabled: !accessBlocked,
    staleTime: Infinity,
  });
  const current = session.data;
  const user = current?.user;
  const mismatch = !!(user && expected && !matches(expected, user));
  const verified = !busy && !session.isFetching && !session.isError;

  useEffect(() => {
    if (!verified) return;
    if (user === null) {
      setExpected(null);
      setAccessBlocked(false);
      setTab('Home');
      setFilters(allPayments);
      setWeek({});
    } else if (user && !mismatch && !expected?.user_id) setExpected(user);
  }, [verified, user, mismatch, expected]);

  useEffect(() => {
    if (decision && (session.isError || mismatch || !user || current?.csrf_token !== decision.token)) setDecision(null);
    if (editor && (session.isError || mismatch || !user || current?.csrf_token !== editor.token)) {
      setEditor(null);
      picking.current = false;
    }
  }, [editor, decision, session.isError, mismatch, user, current?.csrf_token]);

  const actorKey = [...privateKey, user?.user_id, user?.role] as const;

  function blockAccess(token = current?.csrf_token) {
    // A late denial from a previous login must not lock out a new session.
    const latest = cache.getQueryData<Session>(sessionKey);
    if (!user || !latest?.user || !matches(user, latest.user) || token !== latest.csrf_token) return;
    setAccessBlocked(true);
    setEditor(null);
    setDecision(null);
    picking.current = false;
    setTab('Home');
    setFilters(allPayments);
    setWeek({});
    cache.removeQueries({ queryKey: privateKey });
  }

  function refreshFunds() {
    // Reset even a retained or in-flight Home snapshot before its balances can be revealed.
    void cache.resetQueries({ queryKey: [...actorKey, 'Home'] });
    const account = [...actorKey, 'Account'];
    cache.removeQueries({ queryKey: account, type: 'inactive' });
    return cache.invalidateQueries({ queryKey: account });
  }

  function refreshDrafts() {
    cache.removeQueries({ queryKey: [...actorKey, 'Payments'], type: 'inactive' });
    void cache.resetQueries({ queryKey: [...actorKey, 'Home'] });
    // A late import must not replace an open selection. Review revalidates it under lock.
    cache.removeQueries({ queryKey: [...actorKey, 'Weekly'], type: 'inactive' });
    return cache.invalidateQueries({ queryKey: [...actorKey, 'Payments'] });
  }

  const view = useQuery({
    queryKey: [...actorKey, tab, tab === 'Payments' ? filters : tab === 'Weekly' ? week : null],
    queryFn: user ? async ({ signal }) => {
      // Revalidation can rotate the token before React observes the session update.
      const latest = cache.getQueryData<Session>(sessionKey);
      if (!latest?.user || !matches(user, latest.user)) throw new ApiError(401);
      try {
        switch (tab) {
          case 'Home': return { tab, data: await getDashboard(latest.csrf_token, signal) } as const;
          case 'Account': return { tab, data: await getAccount(signal) } as const;
          case 'Payments': return { tab, data: await searchPayments(latest.csrf_token, filters, signal) } as const;
          case 'Tasks': return { tab, ...await loadTasks(user, signal) } as const;
          case 'Weekly': return { tab, ...await loadWeekly(user, week.week_start, signal) } as const;
        }
      } catch (error) {
        if (error instanceof ApiError && [401, 403].includes(error.status)) blockAccess(latest.csrf_token);
        throw error;
      }
    } : skipToken,
    enabled: !!user && !!expected?.user_id && !editor && !decision && !mismatch && active && !leaving &&
      !accessBlocked && verified && (tab !== 'Tasks' || user.role === 'approver') &&
      (tab !== 'Weekly' || user.role === 'operator'),
  });

  useEffect(() => {
    const events = AppState.addEventListener('change', state => {
      const foreground = state === 'active';
      setActive(foreground);
      if (!foreground) {
        if (!picking.current) setEditor(null);
        setDecision(null);
        setFilters(allPayments);
        // Keep the week and review destination, not its private data. Reload after revalidation.
        cache.removeQueries({ queryKey: privateKey });
      } else if (!changingSession.current) {
        void cache.invalidateQueries({ queryKey: sessionKey });
      }
    });
    // Activation can occur between the first render and listener registration.
    setActive(AppState.currentState === 'active');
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
        cache.removeQueries({ queryKey: privateKey });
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
    if (!result.isError && actor && user && matches(user, actor) && !changingSession.current) {
      if (accessBlocked) {
        setAccessBlocked(false);
        return;
      }
      // React may batch the revalidation notifications, so don't rely on enabled toggling.
      await cache.invalidateQueries({ queryKey: privateKey }, { cancelRefetch: false });
    }
  }

  const logout = () => void authenticate();
  if (editor && current?.user?.role === 'operator' && editor.token === current.csrf_token &&
      !mismatch && !accessBlocked && !session.isError && !leaving) {
    // Android's document picker backgrounds the activity. Keep its editor hidden until revalidation.
    const visible = active && verified;
    return (
      <View style={styles.screen}>
        <View style={visible ? styles.page : styles.hidden}>
          <PaymentFlow {...editor} visible={visible} user={current.user} onAccessDenied={blockAccess}
            onPicking={value => { picking.current = value; }}
            onClose={() => {
              cache.removeQueries({ queryKey: privateKey });
              setFilters(allPayments);
              setEditor(null);
            }} />
        </View>
        {!visible && <Notice message={active ? 'Checking your session…' : 'Demo paused'} />}
      </View>
    );
  }
  if (!active) return <Notice message="Demo paused" />;
  if (leaving && user) {
    return busy ? <Notice message="Signing out…" /> : (
      <Notice message="Sign-out not confirmed. Reconnect to finish signing out." retry={logout} />
    );
  }
  if (session.isFetching) return <Notice message="Checking your session…" />;
  if (!current || session.isError) {
    return <Notice message="Cannot reach the local demo. Check that the mobile API is running." retry={retryAccount} />;
  }
  if (current.user === null) {
    return <SignIn presets={current.presets} onSubmit={authenticate} busy={busy} error={loginError} />;
  }
  if (mismatch) {
    return <Notice message="The active account does not match your selection. Sign out to continue."
      logout={logout} />;
  }
  if (accessBlocked) {
    return <Notice message="Your session changed. Check access again." retry={retryAccount} logout={logout} />;
  }
  if (!expected?.user_id) return <Notice message="Loading account…" />;
  function showReview({ week_start, batch_id, request_id }: { week_start: string; batch_id: string; request_id?: string }, recovered = false) {
    cache.removeQueries({ queryKey: privateKey });
    setWeek({ week_start, batch_id, request_id, recovered });
    setTab('Weekly');
    setDecision(null);
  }
  if (decision && decision.token === current.csrf_token && (current.user.role === 'approver' ||
      (current.user.role === 'operator' && decision.target.kind === 'batch'))) {
    return <ApprovalFlow {...decision} user={current.user} onAccessDenied={blockAccess} onRetry={showReview}
      onClose={() => {
        cache.removeQueries({ queryKey: privateKey });
        setWeek({ week_start: week.week_start });
        setDecision(null);
      }} />;
  }
  const openApproval = (target: ApprovalRef, workspaceId: string) =>
    setDecision({ target, workspaceId, token: current.csrf_token });
  const refresh = () => void view.refetch();
  const props = { user: current.user, refreshing: view.isFetching, onRefresh: refresh, onLogout: logout };
  let screen;
  if (view.isError) {
    screen = <Notice message="Account data is unavailable. Check the demo connection." retry={retryAccount} logout={logout} />;
  } else if (tab === 'Payments') {
    screen = <Payments {...props} data={view.data?.tab === 'Payments' ? view.data.data : undefined}
      filters={filters} onFilters={setFilters} onOpen={target => setEditor({ ...target, token: current.csrf_token })}
      onApproval={openApproval} token={current.csrf_token} onIngested={refreshDrafts} onAccessDenied={blockAccess} />;
  } else if (view.data?.tab === 'Weekly' && current.user.role === 'operator') {
    const { data, recovery } = view.data;
    const chooseWeek = (day: string) => {
      if (week.week_start === day && !week.batch_id) refresh();
      else setWeek({ week_start: day });
    };
    screen = week.batch_id && week.batch_id !== data.review?.batch_id
      ? <Notice message="That review is no longer current. Reload the week or check Payments."
          retry={() => setWeek({ week_start: data.week_start, request_id: week.request_id })} logout={logout} />
      : <Weekly key={`${data.workspace_id}:${data.week_start}:${data.review?.batch_id ?? ''}`}
          {...props} data={data} token={current.csrf_token} recovery={recovery} onWeek={chooseWeek}
          deliveredId={week.request_id} recovered={week.recovered} onRefresh={() => chooseWeek(data.week_start)}
          onReviewed={showReview} onOpen={target => {
            // Submission can remove the draft. Its outcome now belongs to batch recovery.
            setWeek({ week_start: data.week_start });
            openApproval(target, data.workspace_id);
          }} onAccessDenied={blockAccess} />;
  } else if (view.data?.tab === 'Tasks' && current.user.role === 'approver') {
    const { data, recovery } = view.data;
    screen = <Tasks {...props} data={data} recovery={recovery} onOpen={target => openApproval(target, data.workspace_id)} />;
  } else if (view.data?.tab === 'Account') {
    screen = <Account {...props} data={view.data.data} token={current.csrf_token}
      onFunded={refreshFunds} onAccessDenied={blockAccess} />;
  } else if (view.data?.tab === 'Home') {
    screen = <Home {...props} data={view.data.data} />;
  } else {
    screen = <Notice message="Loading account…" />;
  }

  return (
    <SafeAreaView style={styles.screen}>
      <View style={styles.page}>{screen}</View>
      <View style={styles.tabs} accessibilityRole="tablist">
        {tabs.map(([name, Icon]) => {
          if (name === 'Tasks' && user?.role !== 'approver') return null;
          if (name === 'Weekly' && user?.role !== 'operator') return null;
          const selected = name === tab;
          const color = selected ? colors.accent : colors.muted;
          return (
            <Pressable key={name} testID={`nav-${name}`} accessibilityRole="tab" accessibilityLabel={name}
              accessibilityState={{ selected }} onPress={() => setTab(name)}
              style={({ pressed }) => [styles.tab, (selected || pressed) && styles.selected]}>
              <Icon color={color} size={21} />
              <Text style={[styles.tabName, { color }]}>{name}</Text>
            </Pressable>
          );
        })}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  page: { flex: 1 },
  hidden: { display: 'none' },
  tabs: { flexDirection: 'row', backgroundColor: colors.white, borderTopWidth: 1, borderTopColor: colors.rule },
  tab: { flex: 1, justifyContent: 'center', alignItems: 'center', paddingVertical: space.sm, gap: space.xs, minHeight: 56 },
  selected: { backgroundColor: colors.blueWash },
  tabName: { fontSize: 13, fontWeight: '600' },
  notice: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.lg, gap: space.md, backgroundColor: colors.paper },
  brand: { color: colors.navy, fontSize: 28, fontWeight: '800', letterSpacing: -1 },
  message: { color: colors.muted, textAlign: 'center', fontSize: 16 },
  action: { color: colors.accent, fontSize: 16, fontWeight: '600' },
  button: { minHeight: 44, justifyContent: 'center', paddingHorizontal: space.md },
});
