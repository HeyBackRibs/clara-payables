import Eye from 'lucide-react-native/icons/eye';
import EyeOff from 'lucide-react-native/icons/eye-off';
import RefreshCw from 'lucide-react-native/icons/refresh-cw';
import { useState } from 'react';
import {
  ActivityIndicator, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View,
  type TextStyle,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import type { Dashboard, User } from './api';
import { brl, colors, space } from './theme';

type Props = {
  user: User;
  data: Dashboard;
  refreshing: boolean;
  onRefresh: () => void;
  onLogout: () => void;
};

function paymentStatus({ status, schedule_paused }: Dashboard['payments']['payments'][number]) {
  const label = status.charAt(0) + status.slice(1).toLowerCase().replaceAll('_', ' ');
  const paused = status === 'AUTHORIZED' ||
    (schedule_paused && ['PENDING_APPROVAL', 'SCHEDULED', 'RETRY_SCHEDULED'].includes(status));
  return paused ? `${label} · paused` : label;
}

function button({ pressed }: { pressed: boolean }) {
  return [styles.button, pressed && styles.pressed];
}

export function Home({ user, data, refreshing, onRefresh, onLogout }: Props) {
  const [masked, setMasked] = useState(true);
  const { account, payments } = data;
  const { counts } = payments;
  const Visibility = masked ? Eye : EyeOff;

  function amount(centavos: string, style?: TextStyle) {
    return (
      <Text style={[styles.value, style]} accessibilityLabel={masked ? 'Amount hidden' : undefined}>
        {masked ? '••••••' : brl(centavos)}
      </Text>
    );
  }

  return (
    <SafeAreaView style={styles.screen}>
      <ScrollView
        contentContainerStyle={styles.content}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}
      >
        <View style={styles.row}>
          <Text style={styles.demo}>Demo · Simulated funds</Text>
          <Pressable accessibilityRole="button" onPress={onLogout} style={button}>
            <Text style={styles.action}>Sign out</Text>
          </Pressable>
        </View>
        <View style={styles.row}>
          <View style={styles.identity}>
            <Text accessibilityRole="header" style={styles.company}>{user.company_name}</Text>
            <Text style={styles.label}>{user.role.charAt(0).toUpperCase() + user.role.slice(1)}</Text>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Refresh"
            accessibilityState={{ busy: refreshing }}
            disabled={refreshing}
            onPress={onRefresh}
            style={button}
          >
            {refreshing ? <ActivityIndicator color={colors.accent} /> : <RefreshCw size={20} color={colors.accent} />}
          </Pressable>
        </View>

        <View style={styles.account}>
          <View style={styles.row}>
            <Text style={styles.available}>Available balance</Text>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={masked ? 'Show amounts' : 'Hide amounts'}
              onPress={() => setMasked(current => !current)}
              style={button}
            >
              <Visibility size={22} color={colors.white} />
            </Pressable>
          </View>
          {amount(account.available_balance_centavos, styles.balance)}
          <View style={styles.row}>
            <View style={styles.support}>
              <Text style={styles.light}>Posted balance</Text>
              {amount(account.posted_balance_centavos, styles.lightValue)}
            </View>
            <View style={styles.support}>
              <Text style={styles.light}>Active holds</Text>
              {amount(account.active_holds_centavos, styles.lightValue)}
            </View>
          </View>
        </View>

        <Text accessibilityRole="header" style={styles.heading}>Payments</Text>
        <View style={[styles.row, styles.counts]}>
          {([['Total', counts.overview], ['Pending', counts.pending], ['Drafts', counts.drafts]] as const)
            .map(([label, count]) => (
              <View key={label} accessible accessibilityLabel={`${label}: ${count}`} style={styles.count}>
                <Text style={styles.label}>{label}</Text>
                <Text style={styles.number}>{count}</Text>
              </View>
            ))}
        </View>
        <View style={styles.row}>
          <Text style={styles.label}>Sent for payment</Text>
          {amount(payments.sent_centavos)}
        </View>
        <View style={[styles.row, styles.pending]}>
          <Text style={styles.label}>Pending approval</Text>
          {amount(payments.pending_centavos)}
        </View>

        <Text accessibilityRole="header" style={styles.heading}>Payments by due date</Text>
        {payments.payments.length === 0 && <Text style={styles.label}>No payments yet.</Text>}
        {payments.payments.slice(0, 3).map(payment => (
          <View key={payment.payment_id} style={styles.payment}>
            <View style={styles.row}>
              <Text style={styles.payee}>{payment.payee_name || 'Unnamed payee'}</Text>
              {amount(payment.amount_centavos)}
            </View>
            <View style={styles.row}>
              <Text style={styles.label}>Due {payment.due_date.split('-').reverse().join('/')}</Text>
              <Text style={styles.label}>{paymentStatus(payment)}</Text>
            </View>
          </View>
        ))}
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  button: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  pressed: { opacity: 0.6 },
  action: { fontSize: 15, color: colors.accent, fontWeight: '600' },
  demo: { fontSize: 14, color: colors.green, fontWeight: '600' },
  identity: { flex: 1, gap: space.xs },
  company: { fontSize: 24, fontWeight: '700', color: colors.ink },
  label: { fontSize: 14, color: colors.muted },
  account: { marginTop: space.md, padding: space.md, paddingTop: space.sm, borderRadius: 16, backgroundColor: colors.navy },
  available: { fontSize: 16, fontWeight: '600', color: colors.mint },
  value: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.ink },
  balance: { fontSize: 34, color: colors.white, marginBottom: space.lg },
  support: { flexGrow: 1, flexBasis: '45%', gap: space.xs },
  light: { fontSize: 14, color: colors.blueWash },
  lightValue: { color: colors.white },
  heading: { fontSize: 20, fontWeight: '700', color: colors.ink, marginTop: space.lg, marginBottom: space.sm },
  counts: { paddingVertical: space.sm, borderBottomColor: colors.rule, borderBottomWidth: 1, marginBottom: space.md },
  count: { flex: 1, gap: space.xs },
  number: { color: colors.ink, fontSize: 22, fontWeight: '600' },
  pending: { marginTop: space.sm },
  payment: { gap: space.xs, paddingVertical: space.md, borderTopColor: colors.rule, borderTopWidth: 1 },
  payee: { flexGrow: 1, flexBasis: '48%', color: colors.ink, fontSize: 16, fontWeight: '600' },
});
