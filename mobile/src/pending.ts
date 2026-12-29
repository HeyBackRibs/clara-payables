import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

import { origin } from './api';

// Only opaque references survive an interruption. Web preview storage is tab-scoped.
export const store = Platform.OS === 'web' ? {
  getItemAsync: async (key: string) => sessionStorage.getItem(key),
  setItemAsync: async (key: string, id: string) => sessionStorage.setItem(key, id),
  deleteItemAsync: async (key: string) => sessionStorage.removeItem(key),
} : SecureStore;

function keyPart(value: string) {
  return value.replace(/[^a-zA-Z0-9-]/g, char => `_${char.charCodeAt(0).toString(16)}_`);
}

export function pendingKey(
  action: 'fund' | 'ingest' | 'start' | 'submit' | 'decision' | 'review' | 'batch' | 'cancel',
  workspaceId: string, userId: string, target?: string,
) {
  const scope = `${action}.${keyPart(origin)}.${workspaceId}.${keyPart(userId)}`;
  return target ? `${scope}.${keyPart(target)}` : scope;
}
