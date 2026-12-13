import type { Point } from './types';

export function parsePoint(latitude: string, longitude: string): Point | null {
  if (!latitude.trim() || !longitude.trim()) return null;
  const lat = Number(latitude), lon = Number(longitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) return null;
  return { latitude: lat, longitude: lon };
}

export function bboxFromBounds(bounds: { west: number; south: number; east: number; north: number }) {
  if (![bounds.west, bounds.south, bounds.east, bounds.north].every(Number.isFinite)) return null;
  if (bounds.west < -180 || bounds.east > 180 || bounds.south < -90 || bounds.north > 90 || bounds.east <= bounds.west || bounds.north <= bounds.south) return null;
  return bounds;
}
