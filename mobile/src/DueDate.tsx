import DateTimePicker from '@react-native-community/datetimepicker';
import { useState } from 'react';
import { Platform, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';

import { colors, space } from './theme';

const timeZone = 'America/Sao_Paulo';
const calendarDay = new Intl.DateTimeFormat('sv-SE', { timeZone });

type Props = { label: string; value: string; onChange: (day: string) => void };

export function DueDate({ label, value, onChange }: Props) {
  const [selection, setSelection] = useState<Date | null>(null);

  function choose(date: Date) {
    onChange(calendarDay.format(date));
    setSelection(null);
  }

  return (
    <View>
      <View style={styles.row}>
        <Text style={styles.label}>{label}</Text>
        {Platform.OS === 'web' ? (
          <TextInput
            accessibilityLabel={label}
            placeholder="YYYY-MM-DD"
            placeholderTextColor={colors.muted}
            value={value}
            onChangeText={onChange}
            maxLength={10}
            style={styles.field}
          />
        ) : (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={label}
            accessibilityValue={{ text: value || 'Any date' }}
            style={styles.button}
            onPress={() => setSelection(new Date(value ? `${value}T12:00:00Z` : Date.now()))}
          >
            <Text style={styles.action}>{value ? value.split('-').reverse().join('/') : 'Any date'}</Text>
          </Pressable>
        )}
        {!!value && (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`Clear ${label.toLowerCase()}`}
            style={styles.button}
            onPress={() => { setSelection(null); onChange(''); }}
          >
            <Text style={styles.action}>Clear</Text>
          </Pressable>
        )}
      </View>
      {selection && (
        <View>
          <DateTimePicker
            accessibilityLabel={`${label} picker`}
            mode="date"
            display={Platform.OS === 'ios' ? 'spinner' : 'default'}
            themeVariant="light"
            timeZoneName={timeZone}
            value={selection}
            onValueChange={(_, date) => Platform.OS === 'ios' ? setSelection(date) : choose(date)}
            onDismiss={() => setSelection(null)}
          />
          {Platform.OS === 'ios' && (
            <View style={styles.row}>
              <Pressable accessibilityRole="button" style={styles.button} onPress={() => setSelection(null)}>
                <Text style={styles.action}>Cancel</Text>
              </Pressable>
              <Pressable accessibilityRole="button" style={styles.button} onPress={() => choose(selection)}>
                <Text style={styles.action}>Set date</Text>
              </Pressable>
            </View>
          )}
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: space.sm },
  label: { color: colors.ink, fontSize: 15, flexGrow: 1 },
  button: { minHeight: 44, minWidth: 44, justifyContent: 'center', alignItems: 'center' },
  action: { color: colors.accent, fontWeight: '600', fontSize: 15 },
  field: { minHeight: 44, paddingHorizontal: space.sm, color: colors.ink, borderColor: colors.border, borderWidth: 1, borderRadius: 8 },
});
