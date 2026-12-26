import type { SummaryPlotCondition } from '@/lib/api/endpoints/study-results';
import { decimalKey, type LevelOrder } from '@/lib/level-order';

export type FactorUnitLabels = Readonly<Record<string, string>>;

/** Catalogue labels describe a unit identity; they never convert factor values. */
export function factorUnitLabel(
  factor: { unit_id: string | null; dimensionless: boolean },
  units: FactorUnitLabels
): string | undefined {
  if (factor.dimensionless) return undefined;
  return (factor.unit_id && units[factor.unit_id]) || 'Unit label unavailable';
}

export const MISSING = 'missing';

export function versionKey(condition: SummaryPlotCondition): string {
  return JSON.stringify([condition.factor_version_id, condition.unit_id, condition.dimensionless]);
}

export function levelKey(condition: SummaryPlotCondition | null): string {
  return condition
    ? JSON.stringify([
        versionKey(condition),
        condition.value_numeric === null
          ? condition.value_categorical
          : decimalKey(condition.value_numeric),
      ])
    : MISSING;
}

export function levelOrder(condition: SummaryPlotCondition): LevelOrder {
  return condition.value_numeric === null
    ? (condition.value_categorical ?? '')
    : Number(condition.value_numeric);
}

export function conditionText(
  condition: SummaryPlotCondition | null,
  source: string,
  units: FactorUnitLabels = {}
): string {
  if (!condition) return `No ${source} value`;
  const unit = condition.value_numeric === null ? '' : factorUnitLabel(condition, units);
  return `${condition.factor_name}: ${condition.value_numeric ?? condition.value_categorical}${unit ? ` ${unit}` : ''}`;
}
