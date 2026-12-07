export type FactorUnitLabels = Readonly<Record<string, string>>;

/** Catalogue labels describe a unit identity; they never convert factor values. */
export function factorUnitLabel(
  factor: { unit_id: string | null; dimensionless: boolean },
  units: FactorUnitLabels
): string | undefined {
  if (factor.dimensionless) return undefined;
  return (factor.unit_id && units[factor.unit_id]) || 'Unit label unavailable';
}
