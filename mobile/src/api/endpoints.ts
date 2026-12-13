import { api, query } from './client';
import type { DepartureWindowInput, JourneyInput, LoginInput, Mode, Point, PreferencesInput, PuraDepartureResponse, RegistrationInput, ResetPasswordInput, RoutingResult, SessionState, StudyArea, Tokens, User } from './types';

export const authApi = {
  register: (input: RegistrationInput) => api<Tokens>('/auth/register', { method: 'POST', body: input }),
  login: (input: LoginInput) => api<Tokens>('/auth/login', { method: 'POST', body: input }),
  verify: (token: string) => api<void>('/auth/verify-email', { method: 'POST', body: { token } }),
  resend: () => api<void>('/auth/resend-verification', { method: 'POST', auth: true }),
  forgot: (email: string) => api<void>('/auth/forgot-password', { method: 'POST', body: { email } }),
  reset: (body: ResetPasswordInput) => api<void>('/auth/reset-password', { method: 'POST', body }),
  logout: () => api<void>('/auth/logout', { method: 'POST', auth: true, retryAuth: false }),
  logoutAll: () => api<void>('/auth/logout-all', { method: 'POST', auth: true }),
  profile: () => api<User>('/users/me', { auth: true }),
  updateProfile: (full_name: string) => api<User>('/users/me', { method: 'PATCH', body: { full_name }, auth: true }),
  preferences: () => api<Record<string, number | boolean>>('/users/me/preferences', { auth: true }),
  updatePreferences: (body: Partial<PreferencesInput>) => api('/users/me/preferences', { method: 'PATCH', body, auth: true }),
  sessions: () => api<{ id: string; device_name: string | null; current: boolean; created_at: string; expires_at: string }[]>('/auth/sessions', { auth: true }),
  revokeSession: (id: string) => api<void>(`/auth/sessions/${encodeURIComponent(id)}`, { method: 'DELETE', auth: true }),
  changePassword: (current_password: string, new_password: string) => api<void>('/auth/change-password', { method: 'POST', body: { current_password, new_password }, auth: true }),
  deleteAccount: (current_password: string) => api<void>('/users/me', { method: 'DELETE', body: { current_password }, auth: true }),
};

export const mapApi = {
  areas: async () => (await api<{ study_areas: StudyArea[] }>('/geospatial/study-areas')).study_areas,
  coverage: (point: Point) => api<{ covered: boolean; study_area: StudyArea | null }>(`/geospatial/coverage?${query({ ...point })}`),
  features: (bbox: { west: number; south: number; east: number; north: number }, study_area_id: string, category?: string) => api(`/geospatial/features?${query({ ...bbox, study_area_id, category })}`),
};

export const routeApi = {
  modes: () => api<{ modes: Mode[]; limitations: string[] }>('/routes/modes'),
  optimize: (body: JourneyInput) => api<RoutingResult>('/routes/optimize', { method: 'POST', body }),
  compare: (body: JourneyInput) => api<RoutingResult>('/routes/compare', { method: 'POST', body }),
  puraStatus: () => api<{ forecast_based_routing: boolean; limitations: string[]; inactive_objectives: Record<string, string> }>('/routes/pura/status'),
  puraDepartures: (body: DepartureWindowInput) => api<PuraDepartureResponse>('/routes/pura/departure-times', { method: 'POST', body }),
  exposure: (body: { study_area: string; edges: { edge_id: string; start?: number; end?: number }[] }) => api<RoutingResult>('/routes/exposure', { method: 'POST', body }),
};

export const environmentApi = {
  current: (point: Point) => api(`/environment/current?${query({ ...point })}`),
  forecast: (point: Point, hours = 24) => api(`/environment/forecast?${query({ ...point, hours })}`),
  providers: () => api<{ open_meteo: string; openaq: string }>('/environment/providers/status'),
  heatLayer: (params: Record<string, string | number>) => api(`/environment/heatmap?${query(params)}`),
  pollutionLayer: (params: Record<string, string | number>) => api(`/environment/pollution-map?${query(params)}`),
};

export const riskApi = {
  catalog: (study_area_id?: string) => api<{ usable_snapshot_available: boolean; snapshot: { id: string; snapshot_freshness: string; attribution: string[] } | null; source_limitations: string[] }>(`/environment/layers?${query({ study_area_id })}`),
  heat: (params: { west: number; south: number; east: number; north: number; study_area_id: string; layer: 'ehes' | 'temperature' | 'heat_index' | 'availability'; snapshot_id?: string; limit?: number }) => api(`/environment/heatmap?${query(params)}`),
  pollution: (params: { west: number; south: number; east: number; north: number; study_area_id: string; layer: string; snapshot_id?: string; limit?: number }) => api(`/environment/pollution-map?${query(params)}`),
  roads: (params: { west: number; south: number; east: number; north: number; study_area_id: string; snapshot_id?: string; limit?: number }) => api(`/environment/road-exposure?${query(params)}`),
};

export const navigationApi = {
  start: (body: { origin: Point; destination: Point; study_area: string; mode: Mode }) => api<SessionState>('/navigation/sessions', { method: 'POST', body, auth: true }),
  startGuest: (body: { origin: Point; destination: Point; study_area: string; mode: Mode }) => api<SessionState>('/navigation/sessions', { method: 'POST', body }),
  state: (id: string, guestToken?: string) => api<SessionState>(`/navigation/sessions/${encodeURIComponent(id)}`, { auth: !guestToken, guestToken }),
  location: (id: string, point: Point & { observed_at: string; accuracy_m: number; speed_mps?: number; heading_degrees?: number; sequence: number }, guestToken?: string) => api<SessionState>(`/navigation/sessions/${encodeURIComponent(id)}/location`, { method: 'POST', body: point, auth: !guestToken, guestToken }),
  transition: (id: string, action: 'pause' | 'resume' | 'reroute' | 'end', guestToken?: string) => api<SessionState>(`/navigation/sessions/${encodeURIComponent(id)}/${action}`, { method: 'POST', auth: !guestToken, guestToken }),
  instructions: (id: string, guestToken?: string) => api<{ current: string; next: string; distance_to_next_m: number }>(`/navigation/sessions/${encodeURIComponent(id)}/instructions`, { auth: !guestToken, guestToken }),
};
