import { ApiError, api } from './client';
import { clearSession, readSession, saveSession } from './session';
import type { Tokens } from './types';

jest.mock('expo-secure-store', () => ({
  AFTER_FIRST_UNLOCK_THIS_DEVICE_ONLY: 'device-only',
  getItemAsync: jest.fn().mockResolvedValue(null),
  setItemAsync: jest.fn().mockResolvedValue(undefined),
  deleteItemAsync: jest.fn().mockResolvedValue(undefined),
}));

describe('typed API client behavior', () => {
  afterEach(async () => { await clearSession(); });
  test('surfaces structured FastAPI errors without hiding the server code', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 404, json: async () => ({ error: { code: 'STUDY_AREA_UNAVAILABLE', message: 'No active coverage.' } }) }) as never;
    await expect(api('/geospatial/study-areas/missing')).rejects.toMatchObject({ status: 404, code: 'STUDY_AREA_UNAVAILABLE', message: 'No active coverage.' });
  });
  test('handles FastAPI no-content operations', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, status: 204 }) as never;
    await expect(api<void>('/auth/logout', { method: 'POST' })).resolves.toBeUndefined();
  });
  test('handles accepted operations that return an empty response', async () => {
    global.fetch = jest.fn().mockResolvedValue({ ok: true, status: 202 }) as never;
    await expect(api<void>('/auth/forgot-password', { method: 'POST', body: { email: 'local@example.test' } })).resolves.toBeUndefined();
  });
  test('does not retry mutations on network errors', async () => {
    const fetchMock = jest.fn().mockRejectedValue(new Error('offline'));
    global.fetch = fetchMock as never;
    await expect(api('/routes/optimize', { method: 'POST', body: {} })).rejects.toThrow('offline');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
  test('provides a stable API error shape', () => {
    expect(new ApiError(503, 'ROUTING_DISABLED', 'Routing is off')).toMatchObject({ name: 'ApiError', status: 503, code: 'ROUTING_DISABLED', message: 'Routing is off' });
  });
  test('serializes simultaneous access-token refresh and retries each request once', async () => {
    const tokens: Tokens = { access_token: 'old-access', refresh_token: 'r'.repeat(43), token_type: 'bearer', expires_in: 900, user: { id: 'local-test', email: 'test@example.invalid', full_name: 'Test', email_verified: false } };
    await saveSession(tokens);
    let refreshes = 0;
    const protectedCalls = new Map<string, number>();
    global.fetch = jest.fn(async (input, init) => {
      const url = String(input);
      if (url.endsWith('/auth/refresh')) { refreshes += 1; return { ok: true, status: 200, json: async () => ({ ...tokens, access_token: 'new-access' }) } as Response; }
      const key = url.slice(url.lastIndexOf('/') + 1);
      const count = (protectedCalls.get(key) ?? 0) + 1;
      protectedCalls.set(key, count);
      if ((init?.headers as Record<string, string>).Authorization === 'Bearer old-access') return { ok: false, status: 401, json: async () => ({ error: { code: 'UNAUTHENTICATED', message: 'Expired' } }) } as Response;
      return { ok: true, status: 200, json: async () => ({ ok: true }) } as Response;
    }) as typeof fetch;
    await Promise.all([api('/private/one', { auth: true }), api('/private/two', { auth: true })]);
    expect(refreshes).toBe(1);
    expect([...protectedCalls.values()]).toEqual([2, 2]);
  });
  test('clears secure session state when the refresh token has been revoked', async () => {
    const tokens: Tokens = { access_token: 'old-access', refresh_token: 'r'.repeat(43), token_type: 'bearer', expires_in: 900, user: { id: 'local-test', email: 'test@example.invalid', full_name: 'Test', email_verified: false } };
    await saveSession(tokens);
    global.fetch = jest.fn(async (input) => String(input).endsWith('/auth/refresh')
      ? { ok: false, status: 401, json: async () => ({ error: { code: 'SESSION_REVOKED', message: 'Session expired.' } }) } as Response
      : { ok: false, status: 401, json: async () => ({ error: { code: 'UNAUTHENTICATED', message: 'Expired.' } }) } as Response) as typeof fetch;
    await expect(api('/private/profile', { auth: true })).rejects.toMatchObject({ status: 401 });
    await expect(readSession()).resolves.toBeNull();
  });
});
