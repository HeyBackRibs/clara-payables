import { useState } from 'react';
import { FlatList, RefreshControl, StyleSheet, Text, View } from 'react-native';

import type { AccountData, LedgerEntry } from './api';
import { DemoAction } from './DemoAction';
import { Balance, PageHeader, type ScreenProps } from './Screen';
import { brl, colors, space } from './theme';

type Props = ScreenProps & {
  data: AccountData;
  token: string;
  onFunded: () => Promise<void>;
  onAccessDenied: () => void;
};

const labels: Record<LedgerEntry['entry_type'], string> = {
  FUNDING: 'Account funded',
  HOLD: 'Funds held',
  DEBIT: 'Payment debited',
  RELEASE: 'Hold released',
  REVERSAL: 'Debit reversed',
};

function Transaction({ entry, masked }: { entry: LedgerEntry; masked: boolean }) {
  // The server already expresses this instant in São Paulo, not the device time zone.
  const [date, time] = entry.created_at_sp.split('T');
  return (
    <View style={styles.entry}>
      <View style={styles.row}>
        <Text style={styles.kind}>{labels[entry.entry_type]}</Text>
        <Text style={styles.amount} accessibilityLabel={masked ? 'Amount hidden' : undefined}>
          {masked ? '••••••' : brl(entry.amount_centavos)}
        </Text>
      </View>
      <Text style={styles.detail}>{date.split('-').reverse().join('/')} · {time.slice(0, 8)}</Text>
      {entry.payment_id !== null && <Text style={styles.detail}>Payment ID: {entry.payment_id}</Text>}
    </View>
  );
}

export function Account({ user, data, token, onFunded, onAccessDenied, refreshing, onRefresh, onLogout }: Props) {
  const [masked, setMasked] = useState(true);
  return (
    <FlatList
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}
      ListHeaderComponent={
        <>
          <PageHeader title="Account" refreshing={refreshing} onRefresh={onRefresh} onLogout={onLogout} />
          {refreshing ? (
            <Text accessibilityLiveRegion="polite" style={styles.detail}>Updating account…</Text>
          ) : (
            <Balance account={data} masked={masked} onToggle={() => setMasked(current => !current)} />
          )}
          {user.role === 'operator' && (
            <DemoAction action="fund" user={user} workspaceId={data.workspace_id} token={token} refreshing={refreshing}
              onApplied={onFunded} onAccessDenied={onAccessDenied} />
          )}
          <View style={styles.heading}>
            <Text accessibilityRole="header" style={styles.title}>Transaction history</Text>
            <Text style={styles.detail}>São Paulo time</Text>
          </View>
        </>
      }
      data={refreshing ? undefined : data.entries}
      keyExtractor={entry => entry.entry_id}
      renderItem={({ item }) => <Transaction entry={item} masked={masked} />}
      ListEmptyComponent={refreshing ? undefined : <Text style={styles.detail}>No account transactions yet.</Text>}
    />
  );
}

const styles = StyleSheet.create({
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl },
  heading: { marginTop: space.lg, marginBottom: space.sm, gap: space.xs },
  title: { fontSize: 20, fontWeight: '700', color: colors.ink },
  entry: { paddingVertical: space.md, gap: space.xs, borderTopWidth: 1, borderTopColor: colors.rule },
  row: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', gap: space.sm },
  kind: { fontSize: 16, fontWeight: '600', color: colors.ink },
  amount: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.ink },
  detail: { fontSize: 14, color: colors.muted },
});
