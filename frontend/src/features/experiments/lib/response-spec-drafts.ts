import type { components } from '@/lib/api/generated/openapi';
import { type FormulaDraft, formulaDraft, withFormula } from '@/lib/quantity-formula';
import { sortedJson } from '@/lib/sorted-json';
import {
  type MethodName,
  type RateChoice,
  RateFitSchema,
  type ScientificSpecV1,
  ScientificSpecV1Schema,
  type SourceKind,
  TiterBasisSchema,
} from '@/lib/validation/experiment-responses.schema';
import {
  type BindingDraft,
  buildWindow,
  defaultEventTolerance,
  type EventToleranceDefaults,
  hours,
  type WindowDraft,
  windowDraft,
} from './response-window-drafts';

export type MetricChoice = {
  id: string;
  code: string;
  display_name: string;
  default_unit_id?: string | null;
  is_active?: boolean;
  rate_choices?: RateChoice[] | null;
};

type TiterBasis = NonNullable<ScientificSpecV1['input']['titer_basis']>;

export const TITER_BASIS_LABELS: Record<TiterBasis, string> = {
  concentration: 'Product concentration',
  cell_content: 'Product per dry cell weight',
  mass_fraction: 'Product mass fraction',
  active_titer: 'Activity concentration',
};

export const SOURCE_LABELS: Record<SourceKind, string> = {
  measurements: 'Time-series measurements',
  assay_results: 'Assay results',
};

const RATE_FIT_LABELS = { linear: 'Linear', log_linear: 'Natural-log linear' };

export function rateFitLabel(fit: string): string {
  return Object.hasOwn(RATE_FIT_LABELS, fit)
    ? RATE_FIT_LABELS[fit as keyof typeof RATE_FIT_LABELS]
    : 'Unknown fit';
}

export type ResponseInputDraft = {
  sourceKind: SourceKind;
  metricId: string;
  assayMethod: string;
  acquisitionPolicy: 'unique' | 'explicit';
  acquisitionBindings: BindingDraft[];
};

export type SpecDraft = WindowDraft &
  ResponseInputDraft & {
    formula?: FormulaDraft;
    method: MethodName;
    includeSuspect: boolean;
    titerBasis: TiterBasis | '';
    densityKgPerL: string;
    outputChoice: string;
    rateFit: string;
    inputBasisChoice: string;
  };

type StoredInput = components['schemas']['SpecInput-Output'];

export function responseInputDraft(input?: StoredInput): ResponseInputDraft {
  const acquisition = input?.acquisition_selection;
  return {
    sourceKind: input?.source_kind ?? 'measurements',
    metricId: input?.metric_id ?? '',
    assayMethod: input?.assay_method ?? '',
    acquisitionPolicy: acquisition?.policy === 'explicit_per_run:v1' ? 'explicit' : 'unique',
    acquisitionBindings:
      acquisition?.policy === 'explicit_per_run:v1'
        ? acquisition.bindings.map((row) => ({
            run_id: row.run_id,
            instance_id: row.acquisition_id,
          }))
        : [],
  };
}

export function buildResponseInput(draft: ResponseInputDraft, errors: string[]): StoredInput {
  if (draft.acquisitionPolicy === 'explicit' && !draft.acquisitionBindings.length)
    errors.push('Bind at least one run to an acquisition.');
  if (draft.sourceKind !== 'assay_results' && draft.assayMethod.trim())
    errors.push('An assay method applies only to assay results.');
  return {
    metric_id: draft.metricId,
    source_kind: draft.sourceKind,
    acquisition_selection:
      draft.acquisitionPolicy === 'explicit'
        ? {
            policy: 'explicit_per_run:v1',
            bindings: draft.acquisitionBindings.map((row) => ({
              run_id: row.run_id,
              acquisition_id: row.instance_id,
            })),
          }
        : { policy: 'unique_eligible_acquisition:v1' },
    assay_method: draft.assayMethod.trim() || null,
  };
}

export function specDraft(spec?: ScientificSpecV1): SpecDraft {
  const parameters =
    spec?.calculation.method === 'event_value:v1' ? spec.calculation.parameters : undefined;
  return {
    rateFit: spec?.calculation.method === 'rate:v1' ? spec.calculation.parameters.fit : 'linear',
    inputBasisChoice:
      spec?.calculation.method === 'rate:v1'
        ? spec.calculation.parameters.input_basis.dimensionless
          ? 'dimensionless'
          : (spec.calculation.parameters.input_basis.unit_id ?? '')
        : '',
    method: spec?.calculation.method ?? 'max:v1',
    ...responseInputDraft(spec?.input),
    ...windowDraft(spec?.selection.window, parameters),
    includeSuspect: spec?.selection.quality.includes('suspect') ?? false,
    titerBasis: spec?.input.titer_basis ?? '',
    densityKgPerL: spec?.input.density_kg_per_l?.toString() ?? '',
    formula: formulaDraft(spec?.formula, spec?.output.unit_id ?? undefined),
    outputChoice:
      spec?.formula?.input_unit_id ??
      (spec ? (spec.output.dimensionless ? 'dimensionless' : (spec.output.unit_id ?? '')) : ''),
  };
}

export function changeScalarMethod(
  draft: SpecDraft,
  method: MethodName,
  metric?: MetricChoice,
  toleranceDefaults?: EventToleranceDefaults
): SpecDraft {
  return {
    ...draft,
    formula: formulaDraft(),
    method,
    ...(method === 'event_value:v1' && !draft.toleranceHours && toleranceDefaults
      ? defaultEventTolerance(toleranceDefaults, draft.sourceKind, metric?.code)
      : {}),
    titerBasis: method === 'rate:v1' ? '' : draft.titerBasis,
    rateFit:
      method === 'rate:v1'
        ? (metric?.rate_choices?.[0]?.approval.fit ?? draft.rateFit)
        : draft.rateFit,
    inputBasisChoice: '',
    outputChoice: method === 'rate:v1' || draft.method === 'rate:v1' ? '' : draft.outputChoice,
    windowKind:
      method === 'event_value:v1'
        ? 'event'
        : draft.windowKind === 'event'
          ? 'all'
          : draft.windowKind,
  };
}

/** The complete effective spec the server stores, or the reasons the draft is not one yet. */
export function buildSpec(
  draft: SpecDraft
): { ok: true; spec: ScientificSpecV1 } | { ok: false; errors: string[] } {
  const errors: string[] = [];
  if (!draft.metricId) errors.push('Choose a metric.');
  if (!draft.outputChoice) errors.push('Choose an output unit.');
  const isEvent = draft.method === 'event_value:v1';
  if (isEvent && draft.windowKind !== 'event')
    errors.push('Value at an event needs an event window.');
  if (!isEvent && draft.windowKind === 'event')
    errors.push('An event window only applies to value at an event.');
  const window = buildWindow(draft, errors);
  const density =
    draft.titerBasis === 'mass_fraction' && draft.densityKgPerL.trim()
      ? Number(draft.densityKgPerL)
      : undefined;
  if (density !== undefined && (!Number.isFinite(density) || density <= 0))
    errors.push('Density must be a positive number in kg/L.');
  if (draft.titerBasis && draft.method === 'rate:v1')
    errors.push('Choose a scalar calculation for a titer basis.');
  if (
    draft.sourceKind !== 'assay_results' &&
    (draft.titerBasis === 'cell_content' ||
      (draft.titerBasis === 'mass_fraction' && density === undefined))
  )
    errors.push('Same-sample titer conversion requires assay results.');
  let calculation: ScientificSpecV1['calculation'];
  const method = draft.method;
  if (method === 'event_value:v1') {
    let tolerance = 0;
    if (draft.eventSelection !== 'exact') {
      const value = hours(draft.toleranceHours, 'Tolerance', errors);
      if (value !== null && value <= 0)
        errors.push('Tolerance must be a positive number of hours.');
      tolerance = value ?? 0;
    }
    calculation = {
      method: 'event_value:v1',
      parameters: {
        selection: draft.eventSelection,
        tolerance_hours: tolerance,
        ...(draft.toleranceRule && draft.eventSelection !== 'exact'
          ? { tolerance_rule: draft.toleranceRule }
          : {}),
      },
    };
  } else if (method === 'rate:v1') {
    if (!draft.inputBasisChoice) errors.push('Choose a reviewed rate input basis.');
    const fit = RateFitSchema.safeParse(draft.rateFit);
    if (!fit.success) return { ok: false, errors: [...errors, 'Choose a supported rate fit.'] };
    calculation = {
      method,
      parameters: {
        fit: fit.data,
        input_basis:
          draft.inputBasisChoice === 'dimensionless'
            ? { unit_id: null, dimensionless: true }
            : { unit_id: draft.inputBasisChoice, dimensionless: false },
      },
    };
  } else {
    calculation = { method, parameters: {} };
  }
  const input = buildResponseInput(draft, errors);
  if (errors.length) return { ok: false, errors };
  const spec = {
    schema_version: 1 as const,
    input: {
      ...input,
      ...(draft.titerBasis ? { titer_basis: TiterBasisSchema.parse(draft.titerBasis) } : {}),
      ...(density === undefined ? {} : { density_kg_per_l: density }),
    },
    selection: {
      window,
      quality: draft.includeSuspect ? (['good', 'suspect'] as const) : (['good'] as const),
      missing_policy: 'no_result_with_reason' as const,
    },
    calculation,
    output:
      draft.outputChoice === 'dimensionless'
        ? { unit_id: null, dimensionless: true }
        : { unit_id: draft.outputChoice, dimensionless: false },
  };
  const parsed = ScientificSpecV1Schema.safeParse(spec);
  if (!parsed.success)
    return { ok: false, errors: parsed.error.issues.map((issue) => issue.message) };
  const effective = draft.formula ? withFormula(parsed.data, draft.formula, errors) : parsed.data;
  return errors.length ? { ok: false, errors } : { ok: true, spec: effective };
}

export function rateChoiceMatches(draft: SpecDraft, choice: RateChoice): boolean {
  return (
    choice.approval.fit === draft.rateFit &&
    (choice.approval.input_basis.dimensionless
      ? 'dimensionless'
      : choice.approval.input_basis.unit_id) === draft.inputBasisChoice &&
    choice.approval.output_unit_id === draft.outputChoice
  );
}

export function rateAuthoringError(
  draft: SpecDraft,
  metrics: readonly MetricChoice[]
): string | null {
  if (draft.method !== 'rate:v1') return null;
  return metrics
    .find((metric) => metric.id === draft.metricId)
    ?.rate_choices?.some((choice) => rateChoiceMatches(draft, choice))
    ? null
    : 'This rate fit, input basis and output unit need a current reviewed approval. Reload the catalog or choose an available rate.';
}

export function sameSpec(a: ScientificSpecV1, original: ScientificSpecV1): boolean {
  const normalized = ScientificSpecV1Schema.safeParse(original);
  return normalized.success && sortedJson(a) === sortedJson(normalized.data);
}
