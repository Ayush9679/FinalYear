import { signOut } from './authActions';
import { readSession, saveSession } from './session';
import type { Tokens } from './types';

jest.mock('expo-secure-store', () => ({
  AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY: 'device-only',
  getItemAsync: jest.fn().mockResolvedValue(null),
  setItemAsync: jest.fn().mockResolvedValue(undefined),
  deleteItemAsync: jest.fn().mockResolvedValue(undefined),
}));

test('secure logout clears local tokens even when server revocation is unavailable', async () => {
  const tokens: Tokens = { access_token: 'access', refresh_token: 'r'.repeat(43), token_type: 'bearer', expires_in: 900, user: { id: 'local-test', email: 'test@example.invalid', full_name: 'Test', email_verified: false } };
  await saveSession(tokens);
  const revoke = jest.fn().mockRejectedValue(new Error('offline'));
  await expect(signOut(revoke)).resolves.toBeUndefined();
  expect(revoke).toHaveBeenCalledTimes(1);
  await expect(readSession()).resolves.toBeNull();
});
