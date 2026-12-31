import type { ScientificSpecV1 } from './validation/experiment-responses.schema';

type Formula = NonNullable<ScientificSpecV1['formula']>;
export type Operand = NonNullable<Formula['right']>;
export type FormulaDraft = {
  operation: Formula['operation'] | '';
  right?: Operand | null;
  factor: string;
  threshold: string;
  comparison: NonNullable<Formula['comparison']>;
  gap: string;
  intercept: string;
  factorUnit: NonNullable<Formula['factor_unit']>;
  leftName: string;
  outputId?: string;
};

export function formulaDraft(formula?: Formula | null, outputId?: string): FormulaDraft {
  return {
    operation: formula?.operation ?? '',
    threshold: formula?.threshold?.toString() ?? '',
    gap: formula?.gap_hours?.toString() ?? '',
    comparison: formula?.comparison ?? 'at_least',
    intercept: formula?.intercept?.toString() ?? '0',
    factor: formula?.factor?.toString() ?? '',
    factorUnit: formula?.factor_unit ?? '1',
    right: formula?.right,
    leftName: formula?.left_name ?? '',
    outputId,
  };
}

export function operand(name: string, spec: ScientificSpecV1, changes = false): Operand[] {
  const { input, selection, calculation, output } = spec;
  const window = selection.window;
  if (
    !name ||
    (changes ? spec.formula?.operation !== 'change:v1' : Boolean(spec.formula)) ||
    (input.titer_basis && input.titer_basis !== 'concentration') ||
    !output.unit_id ||
    calculation.method === 'rate:v1' ||
    calculation.method === 'event_value:v1' ||
    (window.kind !== 'all' && window.kind !== 'interval')
  )
    return [];
  const { metric_id, source_kind, acquisition_selection, assay_method } = input;
  return [
    {
      name,
      input: { metric_id, source_kind, acquisition_selection, assay_method },
      method: calculation.method,
      unit_id: output.unit_id,
      quality: selection.quality,
      window,
    },
  ];
}

export const observedLabels = {
  'first_reach:v1': 'First time at a threshold',
  'episodes:v1': 'Number of episodes',
  'duration:v1': 'Hours meeting a threshold',
  'area:v1': 'Concentration or cell density integral',
  'viable_area:v1': 'Cell density integral with a viability threshold',
  'after_peak:v1': 'First lower reading after peak',
};
export const pointLabels = {
  'change:v1': 'Change between two readings',
  'log_change:v1': 'Natural log of end / start',
  'two_point_rate:v1': 'Rate between two readings',
  'two_point_log_rate:v1': 'Log rate between two readings',
};

export function withFormula(
  spec: ScientificSpecV1,
  draft: FormulaDraft,
  errors: string[]
): ScientificSpecV1 {
  const { operation, right, factor, factorUnit, leftName, outputId } = draft;
  if (!operation) return spec;
  const basis = spec.output.unit_id;
  if (!basis || !outputId || !leftName) {
    errors.push('Choose an input with a catalog unit for this calculation.');
    return spec;
  }
  const observed = operation in observedLabels;
  const threshold = observed && operation !== 'after_peak:v1' && operation !== 'area:v1';
  const gated = operation === 'viable_area:v1';
  const duration = operation === 'duration:v1' || operation === 'area:v1' || gated;
  if (gated) {
    if (!right) errors.push('Choose cell viability in percent.');
    if (Number(draft.threshold) < 0 || Number(draft.threshold) > 100)
      errors.push('Enter a viability threshold from 0 to 100%.');
    if (!['all', 'interval'].includes(spec.selection.window.kind))
      errors.push('Choose all readings or a time interval.');
  }
  if (threshold && (!draft.threshold.trim() || !Number.isFinite(Number(draft.threshold))))
    errors.push('Enter a threshold.');
  if (duration && !(Number(draft.gap) > 0 && Number.isFinite(Number(draft.gap))))
    errors.push('Enter the maximum gap in hours.');
  const timed = operation in pointLabels;
  if (
    (timed || operation === 'change_difference:v1') &&
    (spec.selection.window.kind !== 'interval' ||
      spec.selection.window.start_hours >= spec.selection.window.end_hours)
  )
    errors.push('Choose an interval from the first reading to the second.');
  const linear = operation === 'linear:v1';
  if (linear && (!draft.intercept.trim() || !Number.isFinite(Number(draft.intercept))))
    errors.push('Enter a finite intercept.');
  const scale = operation === 'scale:v1' || linear;
  if (scale && (!factor.trim() || !Number.isFinite(Number(factor))))
    errors.push('Enter a finite factor.');
  if (!scale && !timed && !observed && !right) errors.push('Choose the second quantity.');
  if (!scale && !gated && right && right.unit_id !== basis)
    errors.push('Choose two quantities in the same unit.');
  return {
    ...spec,
    output: { unit_id: outputId, dimensionless: false },
    formula: {
      operation,
      ...(threshold ? { threshold: Number(draft.threshold), comparison: draft.comparison } : {}),
      ...(duration ? { gap_hours: Number(draft.gap) } : {}),
      ...(linear ? { intercept: Number(draft.intercept) } : {}),
      left_name: leftName,
      input_unit_id: basis,
      right:
        gated &&
        right &&
        (spec.selection.window.kind === 'all' || spec.selection.window.kind === 'interval')
          ? { ...right, window: spec.selection.window, quality: spec.selection.quality }
          : scale || timed
            ? null
            : right,
      factor: scale ? Number(factor) : null,
      factor_unit: scale ? factorUnit : null,
    },
  };
}
