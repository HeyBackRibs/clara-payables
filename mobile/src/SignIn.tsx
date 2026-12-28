import Eye from 'lucide-react-native/icons/eye';
import EyeOff from 'lucide-react-native/icons/eye-off';
import { useRef, useState } from 'react';
import {
  Keyboard,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  type TextInputInstance,
  useWindowDimensions,
  View,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import type { Credentials, Presets, Role } from './api';
import { colors, space } from './theme';

type Props = {
  presets: Presets;
  onSubmit: (credentials: Credentials) => void;
  busy: boolean;
  error: string | null;
};

const maxWidth = 480;
const roles = [
  ['operator', 'Operator'],
  ['approver', 'Approver'],
  ['admin', 'Admin'],
] as const;

const inputOptions = {
  autoCapitalize: 'none',
  autoCorrect: false,
  autoComplete: 'off',
  importantForAutofill: 'no',
  textContentType: 'none',
  spellCheck: false,
} as const;

export function SignIn({ presets, onSubmit, busy, error }: Props) {
  const { width, fontScale } = useWindowDimensions();
  const roleWidth = (Math.min(width, maxWidth) - 2 * (space.lg + space.xs)) / roles.length;
  const stackRoles = roleWidth < 80 * fontScale;
  const passwordInput = useRef<TextInputInstance>(null);
  const [role, setRole] = useState<Role | null>(null);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [visible, setVisible] = useState(false);
  const [focused, setFocused] = useState<'email' | 'password' | null>(null);
  const [dismissedError, setDismissedError] = useState<string | null>(null);
  const ready = role !== null && email.trim() !== '' && password !== '' && !busy;
  const VisibilityIcon = visible ? EyeOff : Eye;

  function selectRole(next: Role) {
    setRole(next);
    setEmail(presets[next].email);
    setPassword(presets[next].password);
    setVisible(false);
    setDismissedError(error);
  }

  function submit() {
    if (!ready) return;
    Keyboard.dismiss();
    setVisible(false);
    setDismissedError(null);
    onSubmit({ role, email: email.trim(), password });
  }

  return (
    <SafeAreaView style={styles.screen}>
      <ScrollView
        automaticallyAdjustKeyboardInsets
        keyboardShouldPersistTaps="handled"
        contentContainerStyle={styles.content}
      >
        <View style={styles.brand}>
          <View style={styles.mark} />
          <Text style={styles.wordmark}>Clara</Text>
        </View>
        <View style={styles.form}>
          <View style={styles.group}>
            <Text accessibilityRole="header" style={styles.heading}>Sign in</Text>
            <Text style={styles.hint}>Choose a role to fill in your demo credentials.</Text>
          </View>
          <View style={[styles.roles, stackRoles && styles.stacked]}>
            {roles.map(([value, label]) => (
              <Pressable
                key={value}
                accessibilityRole="button"
                accessibilityState={{ selected: role === value, disabled: busy }}
                disabled={busy}
                onPress={() => selectRole(value)}
                style={({ pressed }) => [
                  styles.role,
                  !stackRoles && styles.segment,
                  role === value && styles.selected,
                  pressed && styles.pressed,
                ]}
              >
                <Text style={[styles.label, role === value && styles.selectedText]}>{label}</Text>
              </Pressable>
            ))}
          </View>
          <View style={styles.group}>
            <Text style={styles.label}>Email</Text>
            <TextInput
              {...inputOptions}
              accessibilityLabel="Email"
              editable={!busy}
              keyboardType="email-address"
              returnKeyType="next"
              onSubmitEditing={() => passwordInput.current?.focus()}
              value={email}
              onChangeText={(text) => {
                setEmail(text);
                setDismissedError(error);
              }}
              onFocus={() => setFocused('email')}
              onBlur={() => setFocused(null)}
              style={[styles.field, styles.input, focused === 'email' && styles.focused]}
            />
          </View>
          <View style={styles.group}>
            <Text style={styles.label}>Password</Text>
            <View style={[styles.field, styles.passwordRow, focused === 'password' && styles.focused]}>
              <TextInput
                {...inputOptions}
                ref={passwordInput}
                accessibilityLabel="Password"
                editable={!busy}
                secureTextEntry={!visible}
                returnKeyType="done"
                value={password}
                onChangeText={(text) => {
                  setPassword(text);
                  setDismissedError(error);
                }}
                onFocus={() => setFocused('password')}
                onBlur={() => setFocused(null)}
                style={[styles.input, styles.password]}
              />
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={visible ? 'Hide password' : 'Show password'}
                disabled={busy}
                onPress={() => setVisible(!visible)}
                style={({ pressed }) => [styles.eye, pressed && styles.pressed]}
              >
                <VisibilityIcon size={21} color={colors.muted} />
              </Pressable>
            </View>
          </View>
          {error && error !== dismissedError && !busy && (
            <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={styles.error}>
              {error}
            </Text>
          )}
          <Pressable
            testID="submit-sign-in"
            accessibilityRole="button"
            accessibilityState={{ disabled: !ready, busy }}
            disabled={!ready}
            onPress={submit}
            style={({ pressed }) => [
              styles.submit,
              pressed && styles.submitting,
              !ready && !busy && styles.disabled,
            ]}
          >
            <Text style={styles.submitText}>{busy ? 'Signing in…' : 'Sign in'}</Text>
          </Pressable>
          <Text style={styles.notice}>Demo · Simulated funds</Text>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  content: {
    flexGrow: 1,
    alignSelf: 'center',
    width: '100%',
    maxWidth,
    paddingHorizontal: space.lg,
    paddingVertical: space.xl,
    gap: space.xxl,
  },
  brand: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  mark: {
    width: 26,
    height: 26,
    borderRadius: 13,
    borderWidth: 7,
    borderColor: colors.accent,
    borderRightColor: colors.paper,
  },
  wordmark: { fontSize: 28, letterSpacing: -1, fontWeight: '800', color: colors.ink },
  form: { gap: space.lg },
  group: { gap: space.sm },
  heading: { color: colors.ink, fontSize: 34, fontWeight: '700', letterSpacing: -1 },
  hint: { color: colors.muted, fontSize: 16 },
  roles: { flexDirection: 'row', padding: space.xs, backgroundColor: colors.soft, borderRadius: 12 },
  stacked: { flexDirection: 'column' },
  segment: { flex: 1 },
  role: {
    minHeight: 44,
    paddingVertical: space.sm,
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: 8,
    borderWidth: 1,
    borderColor: colors.soft,
  },
  selected: { backgroundColor: colors.blueWash, borderColor: colors.accent },
  selectedText: { color: colors.accent },
  pressed: { backgroundColor: colors.rule },
  label: { color: colors.ink, fontSize: 15, fontWeight: '600' },
  field: { borderColor: colors.border, borderWidth: 1, borderRadius: 8 },
  focused: { borderColor: colors.accent, outlineColor: colors.accent, outlineWidth: 1 },
  input: { minHeight: 52, color: colors.ink, fontSize: 16, paddingHorizontal: space.md },
  passwordRow: { flexDirection: 'row', alignItems: 'center' },
  password: { flex: 1, paddingRight: 0 },
  eye: { width: 52, minHeight: 48, alignItems: 'center', justifyContent: 'center', borderRadius: 8 },
  error: { color: colors.error, fontSize: 15 },
  submit: {
    minHeight: 52,
    borderRadius: 8,
    backgroundColor: colors.accent,
    alignItems: 'center',
    justifyContent: 'center',
    padding: space.sm,
  },
  submitting: { backgroundColor: colors.pressed },
  disabled: { opacity: 0.72 },
  submitText: { color: colors.white, fontSize: 17, fontWeight: '600' },
  notice: { color: colors.muted, textAlign: 'center', fontSize: 14 },
});
