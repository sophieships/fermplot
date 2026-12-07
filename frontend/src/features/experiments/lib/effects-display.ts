import { formatMeasurementValue } from '@/lib/format-measurement';

export function formatPValue(value: number): string {
  return value < 0.0001 ? '< 0.0001' : value.toFixed(4);
}

export const percent = (fraction: number) => `${formatMeasurementValue(100 * fraction)}%`;

export function termLabel(factors: readonly string[]) {
  if (factors.length === 2 && factors[0] === factors[1]) return `${factors[0]}²`;
  return factors.length ? factors.join(' × ') : 'Block';
}
