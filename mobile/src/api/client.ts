import { readSession, saveSession, clearSession } from './session';
import { Platform } from 'react-native';
import type { ApiProblem, Tokens } from './types';

const configured = process.env.EXPO_PUBLIC_API_BASE_URL?.trim();
const defaultLocalApi = Platform.OS === 'android' ? 'http://10.0.2.2:8000/api/v1' : 'http://127.0.0.1:8000/api/v1';
export const API_BASE = (configured || (__DEV__ ? defaultLocalApi : '')).replace(/\/$/, '');
if (!API_BASE) throw new Error('The EcoNav service is not configured for this build.');
const parsedApiUrl = new URL(API_BASE);
const hostname = parsedApiUrl.hostname.toLowerCase().replace(/^\[|\]$/g, '');
const privateIpv4 = /^(10\.|127\.|169\.254\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)/.test(hostname);
const privateIpv6 = hostname === '::1' || hostname.startsWith('fc') || hostname.startsWith('fd') || hostname.startsWith('fe80:');
const privateHost = ['localhost'].includes(hostname) || hostname.endsWith('.local') || privateIpv4 || privateIpv6;
const privateDemoHttp = process.env.EXPO_PUBLIC_ALLOW_PRIVATE_HTTP === '1' && parsedApiUrl.protocol === 'http:' && privateHost;
if (parsedApiUrl.username || parsedApiUrl.password) throw new Error('API credentials must never be embedded in EXPO_PUBLIC_API_BASE_URL.');
if (__DEV__ && !privateHost) throw new Error('Development builds accept loopback or private-network API hosts only.');
if (!__DEV__ && parsedApiUrl.protocol !== 'https:' && !privateDemoHttp) throw new Error('Release builds require HTTPS unless explicitly built for a private-network demonstration API.');

export class ApiError extends Error {
  constructor(public readonly status: number, public readonly code: string, message: string) { super(message); this.name = 'ApiError'; }
}

type Options = { method?: string; body?: unknown; auth?: boolean; guestToken?: string; retryAuth?: boolean };
let refreshing: Promise<boolean> | null = null;

async function rotate(): Promise<boolean> {
  const prior = await readSession();
  if (!prior) return false;
  try {
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15_000);
    const response = await fetch(`${API_BASE}/auth/refresh`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ refresh_token: prior.refresh_token }), signal: controller.signal }).finally(() => clearTimeout(timeout));
    if (!response.ok) { if (response.status === 401) await clearSession(); return false; }
    await saveSession(await response.json() as Tokens); return true;
  } catch { return false; }
}

export async function api<T>(path: string, options: Options = {}): Promise<T> {
  const { method = 'GET', body, auth = false, guestToken, retryAuth = true } = options;
  const session = auth ? await readSession() : null;
  const headers: Record<string, string> = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (session) headers.Authorization = `Bearer ${session.access_token}`;
  if (guestToken) headers['X-Navigation-Token'] = guestToken;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15_000);
  const response = await fetch(`${API_BASE}${path}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: controller.signal }).finally(() => clearTimeout(timeout));
  if (response.status === 401 && auth && retryAuth) {
    refreshing ??= rotate().finally(() => { refreshing = null; });
    if (await refreshing) return api<T>(path, { ...options, retryAuth: false });
  }
  if (!response.ok) {
    let problem: ApiProblem = {};
    try { problem = await response.json() as ApiProblem; } catch { /* empty error response */ }
    const error = problem.error ?? problem;
    throw new ApiError(response.status, error.code ?? 'HTTP_ERROR', error.message ?? problem.detail ?? `Request failed (${response.status})`);
  }
  if (response.status === 202 || response.status === 204) return undefined as T;
  return await response.json() as T;
}

export const query = (params: Record<string, string | number | boolean | undefined>) => {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value !== undefined) search.set(key, String(value)); });
  return search.toString();
};
