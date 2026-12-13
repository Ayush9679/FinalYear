import { latestLocation, locationPayload, requireNavigationPermissions } from './navigationPayload';

const sample = (timestamp: number, latitude: number) => ({
  timestamp,
  coords: { latitude, longitude: 77.22, accuracy: null, speed: -1, heading: -1 },
});

describe('navigation location ordering', () => {
  test('selects the newest timestamp even when platform samples arrive out of order', () => {
    expect(latestLocation([sample(2000, 28.62), sample(1000, 28.61)])?.coords.latitude).toBe(28.62);
  });

  test('ignores duplicate and stale timestamps already submitted', () => {
    expect(latestLocation([sample(2000, 28.62), sample(1000, 28.61)], 2000)).toBeNull();
  });

  test('preserves WGS84 order, assigns sequence, and omits unavailable speed and heading', () => {
    expect(locationPayload(sample(2000, 28.62), 4)).toEqual({
      latitude: 28.62,
      longitude: 77.22,
      observed_at: new Date(2000).toISOString(),
      accuracy_m: 50,
      sequence: 4,
    });
  });
});

describe('navigation permission gates', () => {
  test('does not allow navigation when foreground permission is denied', () => {
    expect(() => requireNavigationPermissions(false, true)).toThrow('Location permission is needed');
  });

  test('does not allow background tracking when background permission is denied', () => {
    expect(() => requireNavigationPermissions(true, false)).toThrow('Allow background location');
  });
});
