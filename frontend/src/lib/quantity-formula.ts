import type { ScientificSpecV1 } from './validation/experiment-responses.schema';

type Formula = NonNullable<ScientificSpecV1['formula']>;
export type Operand = NonNullable<Formula['right']>;
export type FormulaDraft = {
  operation: Formula['operation'] | '';
  right?: Operand | null;
  factor: string;
  intercept: string;
  factorUnit: NonNullable<Formula['factor_unit']>;
  leftName: string;
  outputId?: string;
};

export function formulaDraft(formula?: Formula | null, outputId?: string): FormulaDraft {
  return {
    operation: formula?.operation ?? '',
    intercept: formula?.intercept?.toString() ?? '0',
    factor: formula?.factor?.toString() ?? '',
    factorUnit: formula?.factor_unit ?? '1',
    right: formula?.right,
    leftName: formula?.left_name ?? '',
    outputId,
  };
}

export function operand(name: string, spec: ScientificSpecV1): Operand[] {
  const { input, selection, calculation, output } = spec;
  const window = selection.window;
  if (
    !name ||
    spec.formula ||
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
  const linear = operation === 'linear:v1';
  if (linear && (!draft.intercept.trim() || !Number.isFinite(Number(draft.intercept))))
    errors.push('Enter a finite intercept.');
  const scale = operation === 'scale:v1' || linear;
  if (scale && (!factor.trim() || !Number.isFinite(Number(factor))))
    errors.push('Enter a finite factor.');
  if (!scale && !right) errors.push('Choose the second quantity.');
  if (!scale && right && right.unit_id !== basis)
    errors.push('Choose two quantities in the same unit.');
  return {
    ...spec,
    output: { unit_id: outputId, dimensionless: false },
    formula: {
      operation,
      ...(linear ? { intercept: Number(draft.intercept) } : {}),
      left_name: leftName,
      input_unit_id: basis,
      right: scale ? null : right,
      factor: scale ? Number(factor) : null,
      factor_unit: scale ? factorUnit : null,
    },
  };
}
