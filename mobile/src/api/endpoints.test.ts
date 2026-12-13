import { api } from './client';
import { authApi, environmentApi, mapApi, navigationApi, riskApi, routeApi } from './endpoints';

jest.mock('./client', () => ({ api: jest.fn(), query: jest.fn(() => '') }));
const mockApi = jest.mocked(api);

beforeEach(() => mockApi.mockReset());

test('returns an empty real coverage catalog without manufacturing a study area', async () => {
  mockApi.mockResolvedValueOnce({ study_areas: [] } as never);
  await expect(mapApi.areas()).resolves.toEqual([]);
  expect(mockApi).toHaveBeenCalledWith('/geospatial/study-areas');
});

test('sends password recovery to the API contract with the submitted email', async () => {
  mockApi.mockResolvedValueOnce(undefined);
  await authApi.forgot('walker@example.test');
  expect(mockApi).toHaveBeenCalledWith('/auth/forgot-password', { method: 'POST', body: { email: 'walker@example.test' } });
});

test('ends guest navigation using its session token and terminal endpoint', async () => {
  mockApi.mockResolvedValueOnce({ status: 'CANCELLED' } as never);
  await navigationApi.transition('session-1', 'end', 'guest-token');
  expect(mockApi).toHaveBeenCalledWith('/navigation/sessions/session-1/end', { method: 'POST', auth: false, guestToken: 'guest-token' });
});

test('routes all remaining API helpers through their documented endpoint paths', async () => {
  mockApi.mockResolvedValue({} as never);
  const point = { latitude: 28.62, longitude: 77.22 };
  const journey = { origin: point, destination: point, study_area: 'connaught-place', mode: 'balanced' };
  const window = { ...journey, earliest_departure: '2026-11-28T10:00:00Z', latest_departure: '2026-11-28T11:00:00Z' };
  await Promise.all([
    authApi.register({} as never), authApi.login({} as never), authApi.verify('v'), authApi.resend(), authApi.reset({} as never),
    authApi.logout(), authApi.logoutAll(), authApi.profile(), authApi.updateProfile('Walker'), authApi.preferences(),
    authApi.updatePreferences({} as never), authApi.sessions(), authApi.revokeSession('s/1'), authApi.changePassword('old', 'new'), authApi.deleteAccount('pw'),
    mapApi.coverage(point), mapApi.features({ west: 77, south: 28, east: 78, north: 29 }, 'area'),
    routeApi.modes(), routeApi.optimize(journey as never), routeApi.compare(journey as never), routeApi.puraStatus(), routeApi.puraDepartures(window as never), routeApi.exposure({ study_area: 'area', edges: [] }),
    environmentApi.current(point), environmentApi.forecast(point), environmentApi.providers(), environmentApi.heatLayer({ west: 77 }), environmentApi.pollutionLayer({ west: 77 }),
    riskApi.catalog('area'), riskApi.heat({ west: 77, south: 28, east: 78, north: 29, study_area_id: 'area', layer: 'ehes' }),
    riskApi.pollution({ west: 77, south: 28, east: 78, north: 29, study_area_id: 'area', layer: 'pm2_5' }), riskApi.roads({ west: 77, south: 28, east: 78, north: 29, study_area_id: 'area' }),
    navigationApi.start(journey as never), navigationApi.startGuest(journey as never), navigationApi.state('s'),
    navigationApi.location('s', { ...point, observed_at: '2026-11-28T10:00:00Z', accuracy_m: 5, sequence: 1 }), navigationApi.instructions('s'),
  ]);
  expect(mockApi.mock.calls.map(([path]) => path)).toEqual([
    '/auth/register', '/auth/login', '/auth/verify-email', '/auth/resend-verification', '/auth/reset-password',
    '/auth/logout', '/auth/logout-all', '/users/me', '/users/me', '/users/me/preferences', '/users/me/preferences', '/auth/sessions', '/auth/sessions/s%2F1', '/auth/change-password', '/users/me',
    '/geospatial/coverage?', '/geospatial/features?', '/routes/modes', '/routes/optimize', '/routes/compare', '/routes/pura/status', '/routes/pura/departure-times', '/routes/exposure',
    '/environment/current?', '/environment/forecast?', '/environment/providers/status', '/environment/heatmap?', '/environment/pollution-map?',
    '/environment/layers?', '/environment/heatmap?', '/environment/pollution-map?', '/environment/road-exposure?',
    '/navigation/sessions', '/navigation/sessions', '/navigation/sessions/s', '/navigation/sessions/s/location', '/navigation/sessions/s/instructions',
  ]);
});
