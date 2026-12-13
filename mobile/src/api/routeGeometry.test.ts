import { routeFeature } from './routeGeometry';

test('turns valid WGS84 route lines into a GeoJSON feature', () => {
  expect(routeFeature({ type: 'LineString', coordinates: [[77.2, 28.6], [77.21, 28.61]] })).toEqual({
    type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [[77.2, 28.6], [77.21, 28.61]] },
  });
});

test.each([
  { type: 'Point', coordinates: [77.2, 28.6] },
  { type: 'LineString', coordinates: [[77.2, 28.6]] },
  { type: 'LineString', coordinates: [[181, 28.6], [77.21, 28.61]] },
  { type: 'LineString', coordinates: [[77.2, 28.6], ['bad', 28.61]] },
])('ignores unsupported or malformed route geometry: %o', geometry => {
  expect(routeFeature(geometry)).toBeNull();
});
