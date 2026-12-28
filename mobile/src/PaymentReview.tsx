import { useState } from 'react';
import { Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import type { ApprovalCode, Challenge, Quote } from './api';
import { brl, colors, space } from './theme';

type Props = {
  quote: Quote;
  challenge: Challenge | null;
  busy: boolean;
  onContinue: () => void;
  onConfirm: (code: string) => void;
  onBack: () => void;
};

function date(iso: string) {
  return iso.split('-').reverse().join('/');
}

function effect(terms: Challenge) {
  const manual = terms.approval_rule === 'one_approver';
  if (terms.is_scheduled) {
    const slot = `08:00 on ${date(terms.settlement_date)} (São Paulo)`;
    if (!terms.execution_enabled) {
      const action = manual ? 'submit a paused schedule for approval' : 'authorize a paused schedule';
      return `Confirm to ${action} for ${slot}. Execution is paused. No funds will be reserved and neither the payment nor a 12:00 retry will run. Cancel and submit a new review to pay.`;
    }
    const action = manual ? 'request approval to schedule' : 'schedule';
    return `Confirm to ${action} this payment for ${slot}. This includes one retry at 12:00 that day only for a confirmed internal provider error and unchanged terms. No funds will be reserved now.`;
  }
  if (manual) return 'Confirm to submit for approval. No money will be sent.';
  return terms.execution_enabled ? 'Confirm to pay now using simulated funds.'
    : 'Confirm to authorize. Execution is paused; no money will be sent.';
}

function Confirmation({ terms, busy, onConfirm }: Pick<Props, 'busy' | 'onConfirm'> & { terms: Challenge }) {
  if (terms.is_scheduled && (!terms.schedule_enabled || (terms.schedule_paused && terms.execution_enabled))) {
    return <Text accessibilityRole="alert" style={styles.warning}>Scheduling is paused. Go back for a new review.</Text>;
  }
  return (
    <View style={styles.group}>
      <Text style={styles.heading}>{terms.approval_rule === 'one_approver'
        ? `One approver required: ${terms.approver_email || 'not designated'}. You cannot approve your own request.`
        : 'No additional approval required'}</Text>
      <Text style={terms.execution_enabled ? styles.body : styles.warning}>{effect(terms)}</Text>
      <CodeInput terms={terms} busy={busy} onConfirm={onConfirm} />
    </View>
  );
}

export function CodeInput({ terms, busy, onConfirm }: Pick<Props, 'busy' | 'onConfirm'> & { terms: ApprovalCode }) {
  const [code, setCode] = useState('');
  return (
    <View style={styles.group}>
      <Text style={styles.body}>Mock code: {terms.mock_code} · Expires at {terms.expires_at_sp.slice(11, 19)} (São Paulo).</Text>
      <Text style={styles.note}>Valid for 120 seconds. Three failed attempts lock this payment for 15 minutes or until an admin resets it.</Text>
      <Text style={styles.body}>5-digit code</Text>
      <View style={styles.row}>
        <TextInput accessibilityLabel="5-digit code" value={code} onChangeText={setCode} editable={!busy}
          keyboardType="number-pad" autoComplete="off" maxLength={5} style={styles.field} />
        <Pressable accessibilityRole="button" disabled={busy} onPress={() => setCode(terms.mock_code)} style={styles.button}>
          <Text style={styles.action}>Use mock code</Text>
        </Pressable>
      </View>
      <Primary label="Confirm" disabled={busy || !/^[0-9]{5}$/.test(code)} onPress={() => {
        setCode('');
        onConfirm(code);
      }} />
    </View>
  );
}

function Primary({ label, disabled, onPress }: { label: string; disabled: boolean; onPress: () => void }) {
  return (
    <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress}
      style={({ pressed }) => [styles.button, styles.primary, pressed && styles.pressed, disabled && styles.disabled]}>
      <Text style={styles.label}>{label}</Text>
    </Pressable>
  );
}

function detail(label: string, value: string) {
  return (
    <View style={styles.row}>
      <Text style={styles.note}>{label}</Text>
      <Text style={styles.value}>{value}</Text>
    </View>
  );
}

export function PaymentReview({ quote, challenge, busy, onContinue, onConfirm, onBack }: Props) {
  return (
    <View style={styles.group}>
      <View style={styles.summary}>
        <Text style={styles.caption}>{quote.is_scheduled ? 'Scheduled boleto' : 'Pay now'} · Total requested</Text>
        <Text style={styles.total}>{brl(quote.quote_centavos)}</Text>
        <Text style={styles.label}>{quote.payee_name}</Text>
        <Text style={styles.document}>CNPJ or CPF: {quote.payee_document}</Text>
      </View>
      {detail('Due date', date(quote.due_date))}
      {detail('Grace through', quote.settlement_date < quote.due_date
        ? 'Not needed for early payment' : date(quote.effective_due_date))}
      {detail('Requested date', date(quote.requested_date))}
      {detail('Settlement date', date(quote.settlement_date))}
      {quote.cutoff_rolled && (
        <Text style={styles.warning}>{date(quote.requested_date)} was {quote.is_scheduled
          ? 'a closed day' : 'outside the provider’s payment window'}. The quote uses the next business day in São Paulo.</Text>
      )}
      <View style={styles.charges}>
        {detail('Principal', brl(quote.principal_centavos))}
        {detail('One-time fine applied', brl(quote.fine_centavos))}
        {detail('Accrued interest', brl(quote.interest_centavos))}
        <Text style={styles.note}>
          {quote.days_late} {quote.days_late === 1 ? 'day' : 'days'} late · {quote.interest_days} {quote.interest_days === 1 ? 'day' : 'days'} of interest
        </Text>
      </View>
      {challenge ? (
        <Confirmation key={challenge.challenge_id} terms={challenge} busy={busy} onConfirm={onConfirm} />
      ) : (
        <Primary label="Continue to confirmation" disabled={busy} onPress={onContinue} />
      )}
      <Pressable accessibilityRole="button" disabled={busy} onPress={onBack} style={styles.button}>
        <Text style={styles.action}>Back</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  group: { gap: space.sm },
  summary: { padding: space.md, gap: space.xs, marginBottom: space.sm, backgroundColor: colors.navy, borderRadius: 16 },
  caption: { fontSize: 15, fontWeight: '600', color: colors.mint },
  total: { fontSize: 28, fontWeight: '700', color: colors.white, fontVariant: ['tabular-nums'], marginBottom: space.sm },
  document: { fontSize: 14, color: colors.blueWash },
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  charges: { gap: space.sm, borderTopWidth: 1, borderColor: colors.rule, paddingVertical: space.md },
  value: { color: colors.ink, fontSize: 15, fontWeight: '600', fontVariant: ['tabular-nums'] },
  heading: { color: colors.ink, fontSize: 16, fontWeight: '600' },
  body: { color: colors.ink, fontSize: 15, lineHeight: 21 },
  note: { color: colors.muted, fontSize: 14 },
  warning: { color: colors.error, fontSize: 15, lineHeight: 21 },
  field: { flexGrow: 1, minWidth: 120, minHeight: 48, paddingHorizontal: space.md, fontSize: 20, letterSpacing: 3,
    color: colors.ink, backgroundColor: colors.white, borderWidth: 1, borderColor: colors.border, borderRadius: 12 },
  button: { minHeight: 48, justifyContent: 'center', alignItems: 'center', paddingHorizontal: space.sm },
  primary: { borderRadius: 12, backgroundColor: colors.accent },
  disabled: { backgroundColor: colors.muted },
  pressed: { backgroundColor: colors.pressed },
  action: { fontSize: 16, fontWeight: '600', color: colors.accent },
  label: { fontSize: 16, fontWeight: '600', color: colors.white },
});
