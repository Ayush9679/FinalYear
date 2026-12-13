type LocationSample = {
  timestamp: number;
  coords: {
    latitude: number;
    longitude: number;
    accuracy: number | null;
    speed: number | null;
    heading: number | null;
  };
};

export function latestLocation<T extends LocationSample>(samples: T[], afterTimestamp = -Infinity): T | null {
  return samples.reduce<T | null>((latest, sample) => {
    if (sample.timestamp <= afterTimestamp) return latest;
    return !latest || sample.timestamp > latest.timestamp ? sample : latest;
  }, null);
}

export function locationPayload(sample: LocationSample, sequence: number) {
  return {
    latitude: sample.coords.latitude,
    longitude: sample.coords.longitude,
    observed_at: new Date(sample.timestamp).toISOString(),
    accuracy_m: Math.max(1, sample.coords.accuracy ?? 50),
    ...(sample.coords.speed !== null && sample.coords.speed >= 0 ? { speed_mps: sample.coords.speed } : {}),
    ...(sample.coords.heading !== null && sample.coords.heading >= 0 ? { heading_degrees: sample.coords.heading } : {}),
    sequence,
  };
}

export function requireNavigationPermissions(foreground: boolean, background: boolean): void {
  if (!foreground) throw new Error('Location permission is needed to start navigation.');
  if (!background) throw new Error('Allow background location to keep navigation updates running when the screen is locked.');
}
