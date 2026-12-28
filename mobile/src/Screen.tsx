// Hallmark · Index-First · modern-minimal · Clara native · N1b / Ft1 · no motion
// Pre-emit critique: P5 H5 E4 S5 R5 V4
import Eye from 'lucide-react-native/icons/eye';
import EyeOff from 'lucide-react-native/icons/eye-off';
import RefreshCw from 'lucide-react-native/icons/refresh-cw';
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from 'react-native';

import type { Dashboard, User } from './api';
import { brl, colors, space } from './theme';

export type ScreenProps = {
  user: User;
  refreshing: boolean;
  onRefresh: () => void;
  onLogout: () => void;
};

type Visibility = { masked: boolean; onToggle: () => void };

function button({ pressed }: { pressed: boolean }) {
  return [styles.button, pressed && styles.pressed];
}

function EyeButton({ masked, onToggle, light }: Visibility & { light?: boolean }) {
  const Icon = masked ? Eye : EyeOff;
  return (
    <Pressable accessibilityRole="button" accessibilityLabel={masked ? 'Show amounts' : 'Hide amounts'}
      onPress={onToggle} style={button}>
      <Icon size={22} color={light ? colors.white : colors.accent} />
    </Pressable>
  );
}

type HeaderProps = Omit<ScreenProps, 'user'> & { title: string; subtitle?: string } &
  (Visibility | { masked?: never; onToggle?: never });

export function PageHeader({ title, subtitle, refreshing, onRefresh, onLogout, masked, onToggle }: HeaderProps) {
  return (
    <>
      <View style={styles.row}>
        <Text style={styles.demo}>Demo · Simulated funds</Text>
        <Pressable accessibilityRole="button" onPress={onLogout} style={button}>
          <Text style={styles.action}>Sign out</Text>
        </Pressable>
      </View>
      <View style={styles.row}>
        <View style={styles.identity}>
          <Text accessibilityRole="header" style={styles.title}>{title}</Text>
          {subtitle && <Text style={styles.label}>{subtitle}</Text>}
        </View>
        {onToggle && <EyeButton masked={masked} onToggle={onToggle} />}
        <Pressable accessibilityRole="button" accessibilityLabel="Refresh" accessibilityState={{ busy: refreshing }}
          disabled={refreshing} onPress={onRefresh} style={button}>
          {refreshing ? <ActivityIndicator color={colors.accent} /> : <RefreshCw size={20} color={colors.accent} />}
        </Pressable>
      </View>
    </>
  );
}

export function Balance({ account, masked, onToggle }: Visibility & { account: Dashboard['account'] }) {
  function amount(centavos: string, primary = false) {
    return (
      <Text style={[styles.value, primary && styles.balance]} accessibilityLabel={masked ? 'Amount hidden' : undefined}>
        {masked ? '••••••' : brl(centavos)}
      </Text>
    );
  }
  return (
    <View style={styles.account}>
      <View style={styles.row}>
        <Text style={styles.available}>Available balance</Text>
        <EyeButton masked={masked} onToggle={onToggle} light />
      </View>
      {amount(account.available_balance_centavos, true)}
      <View style={styles.row}>
        <View style={styles.support}>
          <Text style={styles.light}>Posted balance</Text>
          {amount(account.posted_balance_centavos)}
        </View>
        <View style={styles.support}>
          <Text style={styles.light}>Active holds</Text>
          {amount(account.active_holds_centavos)}
        </View>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: space.sm },
  button: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  pressed: { opacity: 0.6 },
  action: { fontSize: 15, color: colors.accent, fontWeight: '600' },
  demo: { fontSize: 14, color: colors.green, fontWeight: '600' },
  identity: { flex: 1, gap: space.xs },
  title: { fontSize: 24, fontWeight: '700', color: colors.ink },
  label: { fontSize: 14, color: colors.muted },
  account: { marginTop: space.md, padding: space.md, paddingTop: space.sm, borderRadius: 16, backgroundColor: colors.navy },
  available: { fontSize: 16, fontWeight: '600', color: colors.mint },
  value: { fontSize: 16, fontWeight: '600', fontVariant: ['tabular-nums'], color: colors.white },
  balance: { fontSize: 34, marginBottom: space.lg },
  support: { flexGrow: 1, flexBasis: '45%', gap: space.xs },
  light: { fontSize: 14, color: colors.blueWash },
});
