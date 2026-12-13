import { clearSession } from './session';

export async function signOut(revoke: () => Promise<unknown>): Promise<void> {
  try { await revoke(); } catch { /* local credentials must still be cleared when the server is unavailable */ }
  await clearSession();
}
