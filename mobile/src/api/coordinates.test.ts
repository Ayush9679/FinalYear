import { bboxFromBounds, parsePoint } from './coordinates';
import { query } from './client';

describe('coordinate and query contract helpers', () => {
  test('accepts legal WGS84 limits and preserves latitude/longitude order', () => {
    expect(parsePoint('-90', '180')).toEqual({ latitude: -90, longitude: 180 });
  });
  test('rejects empty, malformed and out-of-range coordinates', () => {
    expect(parsePoint('', '0')).toBeNull();
    expect(parsePoint('NaN', '0')).toBeNull();
    expect(parsePoint('90.01', '0')).toBeNull();
    expect(parsePoint('0', '-180.01')).toBeNull();
  });
  test('rejects invalid bounding boxes before a viewport request', () => {
    expect(bboxFromBounds({ west: 1, south: 2, east: 1, north: 3 })).toBeNull();
    expect(bboxFromBounds({ west: 1, south: 2, east: 3, north: 4 })).toEqual({ west: 1, south: 2, east: 3, north: 4 });
  });
  test('query keeps zero and false and omits absent values', () => {
    expect(query({ latitude: 0, south: -1, active: false, omitted: undefined })).toBe('latitude=0&south=-1&active=false');
  });
});
