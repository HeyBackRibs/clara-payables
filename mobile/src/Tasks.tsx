import ChevronRight from 'lucide-react-native/icons/chevron-right';
import { useState } from 'react';
import { FlatList, Pressable, RefreshControl, StyleSheet, Text, View } from 'react-native';

import type { ApprovalRef, Inbox } from './api';
import { PageHeader, type ScreenProps } from './Screen';
import { brl, colors, space } from './theme';

type Props = ScreenProps & {
  data: Inbox;
  recovery: ApprovalRef | null;
  onOpen: (target: ApprovalRef) => void;
};

export function Tasks({ data, recovery, onOpen, refreshing, onRefresh, onLogout }: Props) {
  const [masked, setMasked] = useState(true);
  return (
    <FlatList
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}
      ListHeaderComponent={
        <View style={styles.header}>
          <PageHeader title="Tasks" subtitle="Assigned to you" masked={masked} onToggle={() => setMasked(current => !current)}
            refreshing={refreshing} onRefresh={onRefresh} onLogout={onLogout} />
          {recovery && (
            <Pressable accessibilityRole="button" disabled={refreshing} onPress={() => onOpen(recovery)}
              style={[styles.primary, refreshing && styles.disabled]}>
              <Text style={styles.primaryText}>Recover decision</Text>
            </Pressable>
          )}
        </View>
      }
      data={refreshing ? undefined : data.approvals}
      keyExtractor={({ kind, id }) => `${kind}-${id}`}
      renderItem={({ item }) => {
        const { kind, id, item_count, requester_email, effective_settlement_date, total_centavos } = item;
        const type = kind === 'batch' ? 'Batch' : 'Payment';
        const title = `${type} · ${item_count} boleto${item_count === 1 ? '' : 's'}`;
        const reference = `${type} ID: ${id}`;
        const date = `Effective date: ${effective_settlement_date.split('-').reverse().join('/')}`;
        const amount = masked ? 'Amount hidden' : brl(total_centavos);
        return (
          <Pressable accessibilityRole="button" testID={`task-${kind}-${id}`}
            accessibilityLabel={`${title}, ${reference}, Requested by ${requester_email}, ${date}, ${amount}`}
            style={styles.task} onPress={() => onOpen({ kind, id })}>
            <View style={styles.body}>
              <View style={styles.row}>
                <Text style={styles.value}>{title}</Text>
                <Text style={styles.value}>{masked ? '••••••' : amount}</Text>
              </View>
              <Text style={styles.label}>{reference}</Text>
              <Text style={styles.label}>Requested by {requester_email}</Text>
              <Text style={styles.label}>{date}</Text>
            </View>
            <ChevronRight size={18} color={colors.accent} />
          </Pressable>
        );
      }}
      ListEmptyComponent={
        <Text accessibilityLiveRegion="polite" style={styles.label}>
          {refreshing ? 'Updating tasks…' : 'No pending tasks.'}
        </Text>
      }
    />
  );
}

const styles = StyleSheet.create({
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl },
  header: { gap: space.sm, paddingBottom: space.md },
  primary: { minHeight: 44, justifyContent: 'center', alignItems: 'center', paddingHorizontal: space.md, backgroundColor: colors.accent, borderRadius: 8 },
  primaryText: { fontSize: 15, fontWeight: '600', color: colors.white },
  disabled: { opacity: 0.6 },
  task: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingVertical: space.md, borderTopWidth: 1, borderTopColor: colors.rule },
  body: { flex: 1, minWidth: 0, gap: space.xs },
  row: { flexDirection: 'row', flexWrap: 'wrap', justifyContent: 'space-between', gap: space.sm },
  value: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.ink },
  label: { fontSize: 14, color: colors.muted },
});
