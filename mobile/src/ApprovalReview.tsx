import { FlatList, Pressable, StyleSheet, Text, View } from 'react-native';

import type { ApprovalDetail, ApprovalItem } from './api';
import { brl, colors, paymentStatus, space } from './theme';

type Props = {
  detail: ApprovalDetail;
  busy: boolean;
  error: string | null;
  onApprove: () => void;
  onReject: () => void;
  onCheck: () => void;
};

function date(iso: string) {
  return iso.split('-').reverse().join('/');
}

function approvalBlock(detail: ApprovalDetail) {
  if (detail.invalidated) return 'Authorization invalidated. The requester must review the batch again.';
  if (detail.locked) return 'Approval is locked. Check status after the lock expires or ask an admin to reset it.';
  if (detail.kind === 'payment' && !detail.quote_id) return 'No reviewed quote. Only rejection is available.';
  if (detail.kind === 'batch' && !detail.execution_enabled) return 'Batch approval is unavailable while execution is paused.';
  if (detail.is_scheduled && (!detail.schedule_enabled || (detail.schedule_paused && detail.execution_enabled))) {
    return 'Scheduling is paused. This request cannot be approved.';
  }
  return null;
}

function explanation(detail: ApprovalDetail) {
  switch (detail.status) {
    case 'PENDING_APPROVAL':
      if (!detail.execution_enabled) return detail.is_scheduled
        ? 'Execution is paused. Approval will not reserve funds or run the scheduled payment or its noon retry.'
        : 'Execution is paused. Approval will not send money.';
      if (detail.is_scheduled) return 'Approval schedules release at 08:00 São Paulo time on the effective date. No funds are reserved now.';
      return 'Approval requests payment now using simulated funds.';
    case 'AUTHORIZED': return 'Execution is paused. No money was sent.';
    case 'SCHEDULED':
    case 'RETRY_SCHEDULED':
      if (detail.schedule_paused) return 'This schedule will not run. The requester must cancel and submit a new review to pay.';
      return detail.status === 'SCHEDULED' ? 'Scheduled for 08:00 São Paulo time. Not paid yet.' : 'Retry scheduled for 12:00 São Paulo time. Not paid yet.';
    case 'PROCESSING':
      if (detail.items.some(item => item.status === 'RETRY_SCHEDULED')) {
        const retry = detail.schedule_paused ? 'Retries are paused.' : 'Only marked boletos can retry at 12:00 São Paulo time.';
        return `${retry} Their holds were released.` +
          (detail.items.some(item => item.status === 'PROCESSING') ? ' Other unresolved payments remain on hold.' : '');
      }
      return 'Funds for unresolved payments remain on hold. Check status without sending another payment.';
    case 'PARTIALLY_SETTLED': return 'Only some payments settled. See each boleto below for its outcome.';
    case 'REJECTED': return 'Rejected without a debit.';
  }
}

function row(label: string, value: string) {
  return (
    <View style={styles.row}>
      <Text style={styles.note}>{label}</Text>
      <Text style={styles.value}>{value}</Text>
    </View>
  );
}

function renderItem(item: ApprovalItem, batch: boolean) {
  return (
    <View style={styles.item}>
      <Text accessibilityRole="header" style={styles.heading}>{item.payee_name || 'Unnamed payee'}</Text>
      {batch && <Text style={styles.note}>Bill ID: {item.id}</Text>}
      <Text style={styles.note}>CNPJ or CPF: {item.payee_document}</Text>
      <Text style={styles.value}>{paymentStatus(item)}</Text>
      {item.rejection_code && <Text style={styles.warning}>Reason: {paymentStatus({ status: item.rejection_code })}</Text>}
      {row('Printed due date', date(item.due_date))}
      {item.effective_due_date && item.effective_due_date !== item.due_date &&
        row('Provider-adjusted due date', date(item.effective_due_date))}
      {row('Principal', brl(item.principal_centavos))}
      {row('Fine', item.fine_centavos === null ? 'Unavailable' : brl(item.fine_centavos))}
      {row('Interest', item.interest_centavos === null ? 'Unavailable' : brl(item.interest_centavos))}
      {row('Amount', brl(item.amount_centavos))}
    </View>
  );
}

export function ApprovalReview({ detail, busy, error, onApprove, onReject, onCheck }: Props) {
  const batch = detail.kind === 'batch';
  const type = batch ? 'Batch' : 'Payment';
  const pending = detail.status === 'PENDING_APPROVAL';
  const block = pending ? approvalBlock(detail) : null;
  const message = block || explanation(detail);
  const approve = batch ? 'Approve batch' : !detail.execution_enabled ? 'Approve only, no payment'
    : detail.is_scheduled ? 'Approve schedule' : 'Approve and Pay';
  const count = detail.items.length;
  const check = (
    <Pressable accessibilityRole="button" disabled={busy} onPress={onCheck}
      style={({ pressed }) => [styles.button, (pressed || busy) && styles.dim]}>
      <Text style={styles.link}>Check status</Text>
    </Pressable>
  );
  return (
    <View style={styles.screen}>
      <FlatList key={`${detail.id}:${detail.status}:${error || ''}`} data={detail.items} renderItem={({ item }) => renderItem(item, batch)}
        keyExtractor={item => item.id} ListHeaderComponent={
          <View style={styles.group}>
            <Text accessibilityRole="header" style={styles.title}>{type} {pending ? 'review' : 'result'}</Text>
            <Text style={styles.note}>{type} ID: {detail.id}</Text>
            {!!error && <Text accessibilityRole="alert" style={styles.warning}>{error}</Text>}
            <View style={styles.summary}>
              <Text accessibilityLiveRegion="polite" style={styles.caption}>{paymentStatus(detail)}</Text>
              <Text style={styles.light}>{batch ? `${count} ${count === 1 ? 'boleto' : 'boletos'} · ` : ''}{detail.paid_centavos === null ? 'Requested total' : 'Approved total'}</Text>
              <Text style={styles.total}>{brl(detail.total_centavos)}</Text>
              {detail.paid_centavos !== null && <Text style={styles.light}>Paid before reversals: {brl(detail.paid_centavos)}</Text>}
            </View>
            {message && <Text style={block || (pending && !detail.execution_enabled) ? styles.warning : styles.body}>{message}</Text>}
            {row('Requester', detail.requester_email)}
            {row('Designated approver', detail.approver_email)}
            {row('Requested date', date(detail.requested_date))}
            {row('Effective settlement date', date(detail.effective_settlement_date))}
            {detail.requested_date !== detail.effective_settlement_date && (
              <Text style={styles.note}>Settlement moved to the next business day in São Paulo.</Text>
            )}
            {pending && check}
          </View>
        } />
      <View style={styles.actions}>
        {pending ? <>
          <Pressable accessibilityRole="button" disabled={busy} onPress={onReject}
            style={({ pressed }) => [styles.button, (pressed || busy) && styles.dim]}>
            <Text style={styles.reject}>Reject</Text>
          </Pressable>
          {!block && <Pressable accessibilityRole="button" disabled={busy} onPress={onApprove}
            style={({ pressed }) => [styles.button, styles.primary, (pressed || busy) && styles.dim]}>
            <Text style={styles.label}>{approve}</Text>
          </Pressable>}
        </> : check}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, width: '100%', maxWidth: 600, alignSelf: 'center', paddingHorizontal: space.md },
  group: { gap: space.sm, paddingBottom: space.sm },
  title: { fontSize: 24, fontWeight: '700', color: colors.ink },
  summary: { padding: space.md, gap: space.xs, backgroundColor: colors.navy, borderRadius: 16 },
  caption: { fontSize: 16, fontWeight: '600', color: colors.mint },
  light: { fontSize: 15, color: colors.blueWash },
  total: { fontSize: 28, fontWeight: '700', color: colors.white, fontVariant: ['tabular-nums'] },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.xs },
  item: { gap: space.sm, borderTopWidth: 1, borderColor: colors.rule, paddingVertical: space.md },
  heading: { color: colors.ink, fontSize: 18, fontWeight: '600' },
  note: { color: colors.muted, fontSize: 14 },
  value: { color: colors.ink, fontSize: 15, fontWeight: '600', fontVariant: ['tabular-nums'] },
  body: { color: colors.ink, fontSize: 15, lineHeight: 21 },
  warning: { color: colors.error, fontSize: 15, lineHeight: 21 },
  actions: { flexDirection: 'row', gap: space.sm, borderTopWidth: 1, borderColor: colors.rule, paddingVertical: space.sm },
  button: { flexGrow: 1, minHeight: 48, justifyContent: 'center', alignItems: 'center', paddingHorizontal: space.sm },
  primary: { flexShrink: 1, borderRadius: 12, backgroundColor: colors.accent },
  dim: { opacity: 0.6 },
  link: { fontSize: 16, fontWeight: '600', color: colors.accent },
  reject: { fontSize: 16, fontWeight: '600', color: colors.error },
  label: { fontSize: 16, fontWeight: '600', textAlign: 'center', color: colors.white },
});
