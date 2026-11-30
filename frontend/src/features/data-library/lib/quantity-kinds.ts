import type { QuantityKind } from '@/lib/api/endpoints/metrics';

export const QUANTITY_KIND_LABELS: Record<QuantityKind, string> = {
  concentration: 'Concentration',
  amount_in_vessel: 'Amount in vessel',
  cumulative_amount_delivered: 'Cumulative amount delivered',
  volume: 'Volume',
  cumulative_volume_withdrawn: 'Cumulative volume withdrawn',
};

export function isQuantityKind(value: string | null): value is QuantityKind {
  return value !== null && Object.hasOwn(QUANTITY_KIND_LABELS, value);
}

const SPECIES_KINDS: ReadonlySet<QuantityKind> = new Set([
  'concentration',
  'amount_in_vessel',
  'cumulative_amount_delivered',
]);

export function takesSpecies(kind: QuantityKind | ''): boolean {
  return kind !== '' && SPECIES_KINDS.has(kind);
}
