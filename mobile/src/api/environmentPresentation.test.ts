import { formatEnvironmentalValue } from './environmentPresentation';

describe('environment value presentation', () => {
  test.each([null, undefined, Number.NaN])('shows unavailable for %s instead of fabricating zero', value => {
    expect(formatEnvironmentalValue(value, '°C')).toBe('—');
  });

  test('keeps an observed numeric zero distinct from unavailable data', () => {
    expect(formatEnvironmentalValue(0, '°C')).toBe('0 °C');
  });
});
