export type FactorUnitLabels = Readonly<Record<string, string>>;

/** Catalogue labels describe a unit identity; they never convert factor values. */
export function factorUnitLabel(
  factor: { unit_id: string | null; dimensionless: boolean },
  units: FactorUnitLabels
): string {
  if (factor.dimensionless) return 'dimensionless';
  return (factor.unit_id && units[factor.unit_id]) || 'Unit label unavailable';
}
