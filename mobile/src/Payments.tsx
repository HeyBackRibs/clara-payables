import ChevronDown from 'lucide-react-native/icons/chevron-down';
import ChevronUp from 'lucide-react-native/icons/chevron-up';
import { useEffect, useState } from 'react';
import { FlatList, Keyboard, Pressable, RefreshControl, StyleSheet, Text, TextInput, View } from 'react-native';

import { paymentStatuses, type ApprovalRef, type PaymentFilters, type PaymentResults, type PaymentRow } from './api';
import { DemoAction } from './DemoAction';
import { DueDate } from './DueDate';
import type { PaymentTarget } from './PaymentFlow';
import { pendingKey, store } from './pending';
import { PageHeader, type ScreenProps } from './Screen';
import { brl, colors, paymentStatus, space } from './theme';

type Props = ScreenProps & {
  data: PaymentResults | undefined;
  filters: PaymentFilters;
  onFilters: (next: PaymentFilters) => void;
  onOpen: (target: PaymentTarget) => void;
  onApproval: (target: ApprovalRef, workspaceId: string) => void;
  token: string;
  onIngested: () => Promise<void>;
  onAccessDenied: () => void;
};

const tabs = [['overview', 'All'], ['pending', 'Pending'], ['drafts', 'Drafts']] as const;
const dates = [['due_from', 'Due from'], ['due_to', 'Due to']] as const;

function calendarDate(iso: string) {
  return iso.split('-').reverse().join('/');
}

type Recovery = PaymentTarget['recovery'];

function NewPayment({ workspace, userId, onPress }: {
  workspace: string; userId: string; onPress: (recovery: Recovery) => void;
}) {
  const [pending, setPending] = useState<Recovery | 'loading' | 'error'>('loading');
  const [attempt, retry] = useState(0);
  useEffect(() => {
    let current = true;
    const read = (kind: 'start' | 'submit') => store.getItemAsync(pendingKey(kind, workspace, userId));
    Promise.all([read('submit'), read('start')]).then(([payment, draft]) => {
      if (current) setPending(payment ? { kind: 'submit', id: payment } : draft ? { kind: 'start', id: draft } : undefined);
    }, () => { if (current) setPending('error'); });
    return () => { current = false; };
  }, [workspace, userId, attempt]);

  if (pending === 'error') {
    return (
      <Pressable accessibilityRole="button" style={styles.primary} onPress={() => {
        setPending('loading');
        retry(n => n + 1);
      }}>
        <Text style={styles.primaryText}>Retry saved request check</Text>
      </Pressable>
    );
  }
  const loading = pending === 'loading';
  return (
    <Pressable accessibilityRole="button" disabled={loading} style={styles.primary}
      onPress={() => { if (!loading) onPress(pending); }}>
      <Text style={styles.primaryText}>{loading ? 'Checking requests…' :
        pending?.kind === 'submit' ? 'Recover payment' : pending ? 'Resume draft' : 'New payment'}</Text>
    </Pressable>
  );
}

function Payment({ row, masked, open }: { row: PaymentRow; masked: boolean; open?: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const Chevron = expanded ? ChevronUp : ChevronDown;
  const name = row.payee_name || 'Unnamed payee';
  const status = paymentStatus(row);
  const due = `Due ${calendarDate(row.due_date)}`;
  const amount = masked ? 'Amount hidden' : brl(row.amount_centavos);

  return (
    <View style={styles.payment}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={`${name}, ${due}, ${status}, ${amount}`}
        accessibilityState={{ expanded }}
        onPress={() => setExpanded(!expanded)}
        style={styles.summary}
      >
        <View style={styles.body}>
          <View style={styles.row}>
            <Text style={styles.name}>{name}</Text>
            <Text style={styles.value}>{masked ? '••••••' : amount}</Text>
          </View>
          <View style={styles.row}>
            <Text style={styles.label}>{due}</Text>
            <Text style={styles.label}>{status}</Text>
          </View>
        </View>
        <Chevron size={18} color={colors.accent} />
      </Pressable>
      {expanded && (
        <View style={styles.details}>
          <Text style={styles.detail}>Document: {row.payee_document}</Text>
          <Text style={styles.detail}>Payment ID: {row.payment_id}</Text>
          {row.batch_id && <Text style={styles.detail}>Parent batch ID: {row.batch_id}</Text>}
          <Text style={styles.detail}>Source: {row.source}</Text>
          <Text style={styles.detail}>Channel: {row.entry_channel}</Text>
          {row.is_scheduled && <Text style={styles.detail}>Timing: Scheduled</Text>}
          {row.effective_settlement_date && (
            <Text style={styles.detail}>Effective settlement date: {calendarDate(row.effective_settlement_date)}</Text>
          )}
          {row.rejection_code && <Text style={styles.detail}>Rejection code: {row.rejection_code}</Text>}
          {row.status === 'REVERSED' && <Text style={styles.detail}>Payment reversed.</Text>}
          {open && (
            <Pressable accessibilityRole="button" style={styles.button} onPress={open}>
              <Text style={styles.action}>{row.batch_id ? 'View batch' : row.status === 'DRAFT' ? 'Open draft' : 'View status'}</Text>
            </Pressable>
          )}
        </View>
      )}
    </View>
  );
}

export function Payments({ user, data, filters, onFilters, onOpen, onApproval, refreshing, onRefresh, onLogout,
  token, onIngested, onAccessDenied }: Props) {
  const open = data && user.role === 'operator' && !refreshing
    ? (row: PaymentRow | null, recovery?: Recovery) =>
      onOpen({ workspaceId: data.workspace_id, scheduleEnabled: data.schedule_enabled, row, recovery })
    : null;
  function rowAction(row: PaymentRow) {
    if (!data || refreshing) return;
    if (user.role === 'approver' && user.user_id === row.designated_approver_id &&
        user.user_id !== row.requester_user_id && row.status !== 'DRAFT') {
      const target: ApprovalRef = row.batch_id ? { kind: 'batch', id: row.batch_id } : { kind: 'payment', id: row.payment_id };
      return () => onApproval(target, data.workspace_id);
    }
    if (!open || row.requester_user_id !== user.user_id) return;
    if (row.batch_id) {
      const id = row.batch_id;
      return () => onApproval({ kind: 'batch', id }, data.workspace_id);
    }
    if (row.status === 'DRAFT' ? row.draft_id : row.has_quote) return () => open(row);
  }

  const [masked, setMasked] = useState(true);
  const [query, setQuery] = useState(filters.q ?? '');
  const [draft, setDraft] = useState<PaymentFilters | null>(null);
  const { due_from: from, due_to: to } = draft ?? filters;
  const invalidDate = [from, to].some(value => {
    if (!value) return false;
    const date = new Date(`${value}T12:00:00Z`);
    return !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000') ||
      !Number.isFinite(date.getTime()) || !date.toISOString().startsWith(value);
  });
  const error = invalidDate ? 'Use a valid date in YYYY-MM-DD format.' :
    from && to && from > to ? 'Due from must be on or before Due to.' : null;
  const changed = query.trim() !== (filters.q ?? '');
  const results = draft || changed ? undefined : data;
  const applied = [
    filters.status && filters.status.replaceAll('_', ' '),
    filters.due_from && `From ${calendarDate(filters.due_from)}`,
    filters.due_to && `To ${calendarDate(filters.due_to)}`,
  ].filter(Boolean).join(' · ');

  function apply() {
    if (error) return;
    Keyboard.dismiss();
    const status = (draft ?? filters).status;
    const q = query.trim();
    setQuery(q);
    setDraft(null);
    onFilters({
      tab: filters.tab,
      ...(q && { q }), ...(status && { status }),
      ...(from && { due_from: from }), ...(to && { due_to: to }),
    });
  }

  function clear() {
    Keyboard.dismiss();
    setDraft(null);
    setQuery('');
    onFilters({ tab: 'overview' });
  }

  return (
    <FlatList
      automaticallyAdjustKeyboardInsets
      keyboardShouldPersistTaps="handled"
      contentContainerStyle={styles.content}
      refreshControl={<RefreshControl refreshing={refreshing} onRefresh={onRefresh} />}
      data={results?.payments}
      keyExtractor={row => row.payment_id}
      renderItem={({ item }) => (
        <Payment row={item} masked={masked} open={rowAction(item)} />
      )}
      ListHeaderComponent={
        <View style={styles.header}>
          <PageHeader title="Payments" masked={masked} onToggle={() => setMasked(!masked)}
            refreshing={refreshing} onRefresh={onRefresh} onLogout={onLogout} />
          {user.role === 'operator' && data && (
            <View style={styles.commands}>
              {open && <View style={styles.command}>
                <NewPayment key={data.workspace_id} workspace={data.workspace_id} userId={user.user_id}
                  onPress={recovery => open(null, recovery)} />
              </View>}
              <View style={styles.command}>
                <DemoAction action="ingest" user={user} workspaceId={data.workspace_id} token={token}
                  refreshing={refreshing} onApplied={onIngested} onAccessDenied={onAccessDenied} />
              </View>
            </View>
          )}
          <View style={styles.row}>
            <TextInput
              testID="payment-search"
              accessibilityLabel="Supplier or document"
              placeholder="Supplier or document"
              placeholderTextColor={colors.muted}
              style={styles.search}
              maxLength={150}
              autoCorrect={false}
              autoCapitalize="none"
              returnKeyType="search"
              value={query}
              onChangeText={setQuery}
              onSubmitEditing={apply}
            />
            {!draft && (
              <Pressable accessibilityRole="button" style={styles.primary} onPress={apply}>
                <Text style={styles.primaryText}>Search</Text>
              </Pressable>
            )}
          </View>
          <View style={styles.row}>
            <Pressable
              accessibilityRole="button"
              accessibilityState={{ expanded: !!draft }}
              style={styles.button}
              onPress={() => { Keyboard.dismiss(); setDraft(draft ? null : filters); }}
            >
              <Text style={styles.action}>{draft ? 'Cancel filters' : 'Filters'}</Text>
            </Pressable>
            <Pressable accessibilityRole="button" style={styles.button} onPress={clear}>
              <Text style={styles.action}>Clear filters</Text>
            </Pressable>
          </View>
          {draft ? (
            <View style={styles.editor}>
              <Text style={styles.value}>Status</Text>
              <View style={styles.choices}>
                {['', ...paymentStatuses].map(status => {
                  const selected = status === (draft.status ?? '');
                  return (
                    <Pressable
                      key={status}
                      accessibilityRole="button"
                      accessibilityState={{ selected }}
                      onPress={() => setDraft({ ...draft, status })}
                      style={[styles.choice, selected && styles.selected]}
                    >
                      <Text style={selected ? styles.primaryText : styles.action}>
                        {status ? status.charAt(0) + status.slice(1).toLowerCase().replaceAll('_', ' ') : 'Any status'}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>
              <Text style={styles.value}>Due dates (inclusive)</Text>
              {dates.map(([key, label]) => (
                <DueDate key={key} label={label} value={draft[key] ?? ''}
                  onChange={value => setDraft({ ...draft, [key]: value })} />
              ))}
              {error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
              <Pressable accessibilityRole="button" style={[styles.primary, !!error && styles.disabled]} disabled={!!error} onPress={apply}>
                <Text style={styles.primaryText}>Apply filters</Text>
              </Pressable>
            </View>
          ) : (
            <>
              {!!applied && <Text style={styles.label}>{applied}</Text>}
              {changed ? <Text style={styles.label}>Search to update results.</Text> : (
                <View style={styles.row}>
                  {tabs.map(([tab, label]) => {
                    const selected = filters.tab === tab;
                    return (
                      <Pressable
                        key={tab}
                        accessibilityRole="tab"
                        accessibilityState={{ selected }}
                        accessibilityLabel={results ? `${label}: ${results.counts[tab]}` : label}
                        onPress={() => onFilters({ ...filters, tab })}
                        style={[styles.tab, selected && styles.active]}
                      >
                        <Text style={selected ? styles.action : styles.label}>{label}</Text>
                        {results && <Text style={styles.value}>{results.counts[tab]}</Text>}
                      </Pressable>
                    );
                  })}
                </View>
              )}
            </>
          )}
        </View>
      }
      ListEmptyComponent={results ? <Text style={styles.label}>No matching payments.</Text> : undefined}
    />
  );
}

const styles = StyleSheet.create({
  content: { width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md, paddingBottom: space.xl },
  header: { gap: space.sm, paddingBottom: space.sm },
  commands: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, alignItems: 'flex-end' },
  command: { flexGrow: 1, flexBasis: 140 },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  search: { flexGrow: 1, flexBasis: '60%', minHeight: 44, backgroundColor: colors.white, color: colors.ink, fontSize: 15, borderRadius: 8, borderWidth: 1, borderColor: colors.border, paddingHorizontal: space.sm },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center' },
  primary: { minHeight: 48, justifyContent: 'center', alignItems: 'center', paddingHorizontal: space.sm, backgroundColor: colors.accent, borderRadius: 12 },
  primaryText: { fontSize: 15, fontWeight: '600', color: colors.white },
  disabled: { opacity: 0.6 },
  action: { fontSize: 15, fontWeight: '600', color: colors.accent },
  editor: { gap: space.sm },
  choices: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  choice: { minHeight: 44, justifyContent: 'center', paddingHorizontal: space.sm, borderRadius: 8, backgroundColor: colors.blueWash },
  selected: { backgroundColor: colors.accent },
  error: { color: colors.error, fontSize: 14 },
  tab: { flexGrow: 1, flexBasis: '28%', minHeight: 44, alignItems: 'center', justifyContent: 'center', gap: space.xs, paddingBottom: space.sm, borderBottomWidth: 2, borderBottomColor: colors.rule },
  active: { borderBottomColor: colors.accent },
  payment: { borderBottomColor: colors.rule, borderBottomWidth: 1 },
  summary: { flexDirection: 'row', alignItems: 'center', gap: space.sm, paddingVertical: space.md },
  body: { flex: 1, gap: space.xs },
  name: { flexGrow: 1, flexBasis: '48%', fontSize: 16, fontWeight: '600', color: colors.ink },
  value: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.ink },
  label: { color: colors.muted, fontSize: 14 },
  details: { gap: space.sm, paddingBottom: space.md },
  detail: { color: colors.ink, fontSize: 15 },
});
