import type { Feature, LineString, MultiLineString } from 'geojson';

type LineGeometry = LineString | MultiLineString;

function validLine(points: unknown): points is number[][] {
  return Array.isArray(points) && points.length >= 2 && points.every(point =>
    Array.isArray(point) && point.length >= 2 && Number.isFinite(point[0]) && Number.isFinite(point[1]) &&
    point[0] >= -180 && point[0] <= 180 && point[1] >= -90 && point[1] <= 90);
}

export function routeFeature(value: unknown): Feature<LineGeometry> | null {
  if (!value || typeof value !== 'object') return null;
  const geometry = value as { type?: unknown; coordinates?: unknown };
  const valid = geometry.type === 'LineString'
    ? validLine(geometry.coordinates)
    : geometry.type === 'MultiLineString' && Array.isArray(geometry.coordinates) &&
      geometry.coordinates.length > 0 && geometry.coordinates.every(validLine);
  if (!valid) return null;
  return { type: 'Feature', properties: {}, geometry: geometry as LineGeometry };
}
