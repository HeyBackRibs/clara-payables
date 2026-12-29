import { CameraView, type BarcodeScanningResult } from 'expo-camera';
import { useCallback, useLayoutEffect, useRef, useState } from 'react';
import { AppState, Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';

import { barcodeLine } from './boleto';
import { colors, space } from './theme';

type Props = { onRead: (line: string) => void; onClose: () => void };

export function BarcodeScanner({ onRead, onClose }: Props) {
  // Native frames can arrive together or after the camera has been removed.
  const status = useRef<'scanning' | 'failed' | 'closed'>('scanning');
  const [error, setError] = useState<'invalid' | 'unavailable' | null>(null);

  const close = useCallback(() => {
    if (status.current === 'closed') return;
    status.current = 'closed';
    onClose();
  }, [onClose]);

  useLayoutEffect(() => {
    status.current = 'scanning';
    return () => { status.current = 'closed'; };
  }, []);

  useLayoutEffect(() => {
    if (AppState.currentState !== 'active') close();
    const subscription = AppState.addEventListener('change', state => {
      if (state !== 'active') close();
    });
    return () => subscription.remove();
  }, [close]);

  // Expo maps both AVFoundation .interleaved2of5 and .itf14 to "itf14", like Android FORMAT_ITF.
  function read({ type, data }: BarcodeScanningResult) {
    if (status.current !== 'scanning' || AppState.currentState !== 'active') return;
    const line = type === 'itf14' && typeof data === 'string' ? barcodeLine(data) : null;
    if (!line) {
      setError('invalid');
      return;
    }
    status.current = 'closed';
    onRead(line);
  }

  function unavailable() {
    if (status.current !== 'scanning') return;
    status.current = 'failed';
    setError('unavailable');
  }

  return (
    <Modal presentationStyle="fullScreen" onRequestClose={close}>
      <SafeAreaView style={styles.screen}>
        <ScrollView contentContainerStyle={styles.content}>
          <Text style={styles.hint}>Demo · Simulated funds</Text>
          <Text accessibilityRole="header" style={styles.title}>Scan boleto</Text>
          <Pressable accessibilityRole="button" onPress={close}
            style={({ pressed }) => [styles.button, pressed && styles.pressed]}>
            <Text style={styles.action}>Enter manually</Text>
          </Pressable>
          {error && (
            <Text accessibilityRole="alert" accessibilityLiveRegion="polite" style={styles.error}>
              {error === 'unavailable' ? 'Camera unavailable. Enter the code manually.' :
                'Invalid boleto barcode. Try again or enter the code manually.'}
            </Text>
          )}
          {error !== 'unavailable' && (
            <>
              <Text style={styles.hint}>Fit the entire barcode in the frame. No camera preview? Enter the code manually.</Text>
              <View style={styles.preview}>
                <CameraView testID="boleto-camera" style={StyleSheet.absoluteFill} facing="back"
                  barcodeScannerSettings={{ barcodeTypes: ['itf14'] }} onBarcodeScanned={read} onMountError={unavailable} />
                <View pointerEvents="none" style={styles.frame} />
              </View>
            </>
          )}
        </ScrollView>
      </SafeAreaView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.paper },
  content: { flexGrow: 1, gap: space.md, paddingVertical: space.md },
  title: { marginHorizontal: space.md, fontSize: 24, fontWeight: '700', color: colors.ink },
  button: { marginHorizontal: space.md, minHeight: 48, padding: space.sm, alignItems: 'center',
    justifyContent: 'center', backgroundColor: colors.accent, borderRadius: 8 },
  pressed: { backgroundColor: colors.pressed },
  action: { color: colors.white, fontSize: 16, fontWeight: '600' },
  hint: { marginHorizontal: space.md, fontSize: 16, color: colors.muted },
  error: { marginHorizontal: space.md, fontSize: 16, color: colors.error },
  preview: { flexGrow: 1, minHeight: 200, justifyContent: 'center', backgroundColor: colors.navy },
  frame: { marginHorizontal: space.md, aspectRatio: 4, borderWidth: 3, borderColor: colors.mint, borderRadius: 8 },
});
