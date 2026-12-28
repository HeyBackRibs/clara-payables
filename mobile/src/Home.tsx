import { useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import type { Dashboard } from './api';
import { Balance, PageHeader, type ScreenProps } from './Screen';
import { brl, colors, paymentStatus, space } from './theme';

type Props = ScreenProps & { data: Dashboard };

export function Home({ user, data, refreshing, onRefresh, onLogout }: Props) {
  const [masked, setMasked] = useState(true);
  const { account, payments } = data;
  const { counts } = payments;

  function amount(centavos: string) {
    return (
      <Text style={styles.value} accessibilityLabel={masked ? 'Amount hidden' : undefined}>
        {masked ? '••••••' : brl(centavos)}
      </Text>
    );
  }

  return (
    <ScrollView
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}
    >
        <PageHeader title={user.company_name} subtitle={user.role.charAt(0).toUpperCase() + user.role.slice(1)}
          refreshing={refreshing} onRefresh={onRefresh} onLogout={onLogout} />
        <Balance account={account} masked={masked} onToggle={() => setMasked(current => !current)} />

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
  );
}

const styles = StyleSheet.create({
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  label: { fontSize: 14, color: colors.muted },
  value: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.ink },
  heading: { fontSize: 20, fontWeight: '700', color: colors.ink, marginTop: space.lg, marginBottom: space.sm },
  counts: { paddingVertical: space.sm, borderBottomColor: colors.rule, borderBottomWidth: 1, marginBottom: space.md },
  count: { flex: 1, gap: space.xs },
  number: { color: colors.ink, fontSize: 22, fontWeight: '600' },
  pending: { marginTop: space.sm },
  payment: { gap: space.xs, paddingVertical: space.md, borderTopColor: colors.rule, borderTopWidth: 1 },
  payee: { flexGrow: 1, flexBasis: '48%', color: colors.ink, fontSize: 16, fontWeight: '600' },
});
