export function formatEnvironmentalValue(value: number | null | undefined, unit: string): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return `${value} ${unit}`.trim();
}
