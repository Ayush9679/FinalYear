import * as SecureStore from 'expo-secure-store';
import type { Tokens, User } from './types';

const KEY = 'econav.auth.v1';
export type AuthSession = Pick<Tokens, 'access_token' | 'refresh_token' | 'expires_in'> & { user: User; savedAt: number };
let memory: AuthSession | null = null;

export async function readSession(): Promise<AuthSession | null> {
  if (memory) return memory;
  const raw = await SecureStore.getItemAsync(KEY);
  if (!raw) return null;
  try { memory = JSON.parse(raw) as AuthSession; return memory; }
  catch { await SecureStore.deleteItemAsync(KEY); return null; }
}

export async function saveSession(tokens: Tokens): Promise<AuthSession> {
  const value: AuthSession = { access_token: tokens.access_token, refresh_token: tokens.refresh_token, expires_in: tokens.expires_in, user: tokens.user, savedAt: Date.now() };
  memory = value;
  await SecureStore.setItemAsync(KEY, JSON.stringify(value), { keychainAccessible: SecureStore.AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY });
  return value;
}

export async function clearSession(): Promise<void> { memory = null; await SecureStore.deleteItemAsync(KEY); }
