import type { QuantityKind } from '@/lib/validation/metrics.schema';

export const QUANTITY_KIND_LABELS: Record<QuantityKind, string> = {
  concentration: 'Concentration',
  amount_in_vessel: 'Amount in vessel',
  cumulative_amount_delivered: 'Cumulative amount delivered',
  volume: 'Volume',
  cumulative_volume_withdrawn: 'Cumulative volume withdrawn',
};

const SPECIES_KINDS: ReadonlySet<QuantityKind> = new Set([
  'concentration',
  'amount_in_vessel',
  'cumulative_amount_delivered',
]);

export function takesSpecies(kind: QuantityKind | ''): boolean {
  return kind !== '' && SPECIES_KINDS.has(kind);
}
