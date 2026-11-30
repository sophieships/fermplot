import type { ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { sortedJson } from '@/lib/sorted-json';
import {
  type AnalysisScale,
  type EventSelection,
  type MethodName,
  type RateChoice,
  RateFitSchema,
  type ResponseBatch,
  ResponseBatchSchema,
  ResponseDecimalSchema,
  type ResponseObjective,
  type ScientificSpecV1,
  ScientificSpecV1Schema,
  type SourceKind,
} from '@/lib/validation/experiment-responses.schema';
import type { PreparedBatch } from './design-drafts';

export type MetricChoice = {
  id: string;
  code: string;
  display_name: string;
  default_unit_id?: string | null;
  is_active?: boolean;
  rate_choices?: RateChoice[] | null;
};

export const RESPONSE_CAPACITY = 12;
export const RESPONSE_PAGE_SIZE = 20;
export const DIMENSIONLESS_UNSUPPORTED =
  'No approved plan covers a dimensionless value. Choose a unit.';

export const METHOD_LABELS: Record<MethodName, string> = {
  'min:v1': 'Minimum',
  'max:v1': 'Maximum',
  'sample_mean:v1': 'Mean of observations',
  'last:v1': 'Last observation',
  'event_value:v1': 'Value at an event',
  'rate:v1': 'Rate',
};
export const OBJECTIVE_LABELS: Record<ResponseObjective, string> = {
  descriptive: 'Descriptive',
  maximize: 'Maximize',
  minimize: 'Minimize',
  target: 'Target value',
  within_range: 'Within range',
};
export const SCALE_LABELS: Record<AnalysisScale, string> = { raw: 'Raw', log: 'Log' };
export const SOURCE_LABELS: Record<SourceKind, string> = {
  measurements: 'Time-series measurements',
  assay_results: 'Assay results',
};
export const EVENT_SELECTION_LABELS: Record<EventSelection, string> = {
  exact: 'At the event instant',
  prior: 'Latest before or at the event',
  next: 'Earliest at or after the event',
  nearest: 'Nearest to the event',
};

const RATE_FIT_LABELS = { linear: 'Linear', log_linear: 'Natural-log linear' };

export function rateFitLabel(fit: string): string {
  return Object.hasOwn(RATE_FIT_LABELS, fit)
    ? RATE_FIT_LABELS[fit as keyof typeof RATE_FIT_LABELS]
    : 'Unknown fit';
}

export type BindingDraft = { run_id: string; instance_id: string };
export type WindowKind = 'all' | 'interval' | 'phase' | 'event';

export type SpecDraft = {
  method: MethodName;
  sourceKind: SourceKind;
  metricId: string;
  assayMethod: string;
  acquisitionPolicy: 'unique' | 'explicit';
  acquisitionBindings: BindingDraft[];
  windowKind: WindowKind;
  startHours: string;
  endHours: string;
  phasePolicy: 'unique_type' | 'explicit';
  phaseType: string;
  phaseBindings: BindingDraft[];
  eventPolicy: 'unique_type' | 'explicit';
  eventType: string;
  eventBindings: BindingDraft[];
  includeSuspect: boolean;
  eventSelection: EventSelection;
  toleranceHours: string;
  outputChoice: string;
  rateFit: string;
  inputBasisChoice: string;
};

export type ResponseDraft = {
  key: string;
  original?: ResponseDefinition;
  label: string;
  position: string;
  objective: ResponseObjective;
  targetValue: string;
  rangeLow: string;
  rangeHigh: string;
  isPrimary: boolean;
  analysisScale: AnalysisScale;
  spec: SpecDraft;
  retire: boolean;
};

const numberText = (value: number | undefined) => (value === undefined ? '' : String(value));

export function specDraft(spec?: ScientificSpecV1): SpecDraft {
  const window = spec?.selection.window;
  const acquisition = spec?.input.acquisition_selection;
  const phase = window?.kind === 'phase' ? window.phase : undefined;
  const event = window?.kind === 'event' ? window.event : undefined;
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
    sourceKind: spec?.input.source_kind ?? 'measurements',
    metricId: spec?.input.metric_id ?? '',
    assayMethod: spec?.input.assay_method ?? '',
    acquisitionPolicy: acquisition?.policy === 'explicit_per_run:v1' ? 'explicit' : 'unique',
    acquisitionBindings:
      acquisition?.policy === 'explicit_per_run:v1'
        ? acquisition.bindings.map((row) => ({
            run_id: row.run_id,
            instance_id: row.acquisition_id,
          }))
        : [],
    windowKind: window?.kind ?? 'all',
    startHours: numberText(window?.kind === 'interval' ? window.start_hours : undefined),
    endHours: numberText(window?.kind === 'interval' ? window.end_hours : undefined),
    phasePolicy: phase?.policy === 'explicit_per_run:v1' ? 'explicit' : 'unique_type',
    phaseType: phase?.policy === 'unique_phase_type:v1' ? phase.phase_type : '',
    phaseBindings:
      phase?.policy === 'explicit_per_run:v1'
        ? phase.bindings.map((row) => ({ run_id: row.run_id, instance_id: row.phase_id }))
        : [],
    eventPolicy: event?.policy === 'explicit_per_run:v1' ? 'explicit' : 'unique_type',
    eventType: event?.policy === 'unique_event_type:v1' ? event.event_type : '',
    eventBindings:
      event?.policy === 'explicit_per_run:v1'
        ? event.bindings.map((row) => ({ run_id: row.run_id, instance_id: row.event_id }))
        : [],
    includeSuspect: spec?.selection.quality.includes('suspect') ?? false,
    eventSelection: parameters?.selection ?? 'nearest',
    toleranceHours: numberText(
      parameters && parameters.selection !== 'exact' ? parameters.tolerance_hours : undefined
    ),
    outputChoice: spec
      ? spec.output.dimensionless
        ? 'dimensionless'
        : (spec.output.unit_id ?? '')
      : '',
  };
}

export function responseDraft(definition?: ResponseDefinition, position = 1): ResponseDraft {
  return {
    key: definition?.id ?? crypto.randomUUID(),
    original: definition,
    label: definition?.label ?? '',
    position: String(definition?.position ?? position),
    objective: definition?.objective ?? 'descriptive',
    targetValue: definition?.target_value ?? '',
    rangeLow: definition?.range_low ?? '',
    rangeHigh: definition?.range_high ?? '',
    isPrimary: definition?.is_primary ?? false,
    analysisScale: definition?.analysis_scale ?? 'raw',
    spec: specDraft(definition?.active_spec.spec),
    retire: false,
  };
}

function hours(value: string, label: string, errors: string[]): number | null {
  const number = Number(value.trim());
  if (value.trim() === '' || !Number.isFinite(number)) {
    errors.push(`${label}: enter a finite number of hours.`);
    return null;
  }
  return number;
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
  let window: ScientificSpecV1['selection']['window'] = { kind: 'all' };
  if (draft.windowKind === 'interval') {
    const start = hours(draft.startHours, 'Window start', errors);
    const end = hours(draft.endHours, 'Window end', errors);
    if (start !== null && end !== null) {
      if (start > end) errors.push('The window start must not exceed its end.');
      window = { kind: 'interval', start_hours: start, end_hours: end };
    }
  } else if (draft.windowKind === 'phase') {
    if (draft.phasePolicy === 'unique_type') {
      if (!draft.phaseType.trim()) errors.push('Name the phase type.');
      window = {
        kind: 'phase',
        phase: { policy: 'unique_phase_type:v1', phase_type: draft.phaseType.trim() },
      };
    } else {
      if (!draft.phaseBindings.length) errors.push('Bind at least one run to a phase.');
      window = {
        kind: 'phase',
        phase: {
          policy: 'explicit_per_run:v1',
          bindings: draft.phaseBindings.map((row) => ({
            run_id: row.run_id,
            phase_id: row.instance_id,
          })),
        },
      };
    }
  } else if (draft.windowKind === 'event') {
    if (draft.eventPolicy === 'unique_type') {
      if (!draft.eventType.trim()) errors.push('Name the event type.');
      window = {
        kind: 'event',
        event: { policy: 'unique_event_type:v1', event_type: draft.eventType.trim() },
      };
    } else {
      if (!draft.eventBindings.length) errors.push('Bind at least one run to an event.');
      window = {
        kind: 'event',
        event: {
          policy: 'explicit_per_run:v1',
          bindings: draft.eventBindings.map((row) => ({
            run_id: row.run_id,
            event_id: row.instance_id,
          })),
        },
      };
    }
  }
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
      parameters: { selection: draft.eventSelection, tolerance_hours: tolerance },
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
  if (draft.acquisitionPolicy === 'explicit' && !draft.acquisitionBindings.length)
    errors.push('Bind at least one run to an acquisition.');
  if (draft.sourceKind !== 'assay_results' && draft.assayMethod.trim())
    errors.push('An assay method applies only to assay results.');
  if (errors.length) return { ok: false, errors };
  const spec = {
    schema_version: 1 as const,
    input: {
      metric_id: draft.metricId,
      source_kind: draft.sourceKind,
      acquisition_selection:
        draft.acquisitionPolicy === 'explicit'
          ? {
              policy: 'explicit_per_run:v1' as const,
              bindings: draft.acquisitionBindings.map((row) => ({
                run_id: row.run_id,
                acquisition_id: row.instance_id,
              })),
            }
          : { policy: 'unique_eligible_acquisition:v1' as const },
      assay_method:
        draft.sourceKind === 'assay_results' && draft.assayMethod.trim()
          ? draft.assayMethod.trim()
          : null,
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
  return { ok: true, spec: parsed.data };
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

function sameSpec(a: ScientificSpecV1, original: ScientificSpecV1): boolean {
  const normalized = ScientificSpecV1Schema.safeParse(original);
  return normalized.success && sortedJson(a) === sortedJson(normalized.data);
}

// Exact decimal order without float rounding: both sides are scaled to one integer width.
export function compareDecimal(a: string, b: string): number {
  const parse = (text: string) => {
    const match = /^([+-]?)(?:(\d+)(?:\.(\d*))?|\.(\d+))(?:[eE]([+-]?\d+))?$/.exec(text.trim());
    if (!match) throw new Error(`Not a decimal: ${text}`);
    const fraction = match[3] ?? match[4] ?? '';
    const digits = `${match[2] ?? ''}${fraction}`;
    return { negative: match[1] === '-', digits, scale: fraction.length - Number(match[5] ?? 0) };
  };
  const left = parse(a);
  const right = parse(b);
  const scale = Math.max(left.scale, right.scale, 0);
  const widen = (value: { negative: boolean; digits: string; scale: number }) =>
    BigInt(value.digits || '0') *
    BigInt(10) ** BigInt(scale - value.scale) *
    BigInt(value.negative ? -1 : 1);
  const difference = widen(left) - widen(right);
  return difference === BigInt(0) ? 0 : difference < BigInt(0) ? -1 : 1;
}

function decimalField(value: string, label: string, errors: string[]): string | null {
  if (!value.trim()) return null;
  const parsed = ResponseDecimalSchema.safeParse(value);
  if (!parsed.success) {
    errors.push(`${label}: ${parsed.error.issues[0]?.message ?? 'enter a decimal value.'}`);
    return null;
  }
  return parsed.data;
}

export function moveDraft(
  drafts: ResponseDraft[],
  key: string,
  direction: -1 | 1
): ResponseDraft[] {
  const index = drafts.findIndex((row) => row.key === key);
  const target = index + direction;
  if (index < 0 || target < 0 || target >= drafts.length) return drafts;
  const next = [...drafts];
  [next[index], next[target]] = [next[target], next[index]];
  return next.map((row, order) => ({ ...row, position: String(order + 1) }));
}

/**
 * The atomic batch: changed definition fields only, explicit null to clear a target or range,
 * and a spec only when its effective content differs so a context-only edit keeps the version.
 */
export function prepareResponses(
  drafts: ResponseDraft[],
  untouchedActive: readonly ResponseDefinition[],
  metrics: readonly MetricChoice[] = []
): PreparedBatch<ResponseBatch> {
  const rows: Record<string, unknown>[] = [];
  const labels: string[] = [];
  const errors: string[] = [];
  const activeLabels = untouchedActive.map((row) => row.label);
  let primaries = untouchedActive.filter((row) => row.is_primary).length;
  let active = untouchedActive.length;
  drafts.forEach((draft, index) => {
    const label = draft.label.trim() || draft.original?.label || `Response ${index + 1}`;
    if (draft.retire) {
      if (draft.original) {
        rows.push({ id: draft.original.id, retire: true });
        labels.push(label);
      }
      return;
    }
    active += 1;
    if (draft.isPrimary) primaries += 1;
    if (!draft.label.trim()) errors.push(`${label}: enter a label.`);
    if (activeLabels.includes(draft.label.trim())) errors.push(`${label}: labels must be unique.`);
    activeLabels.push(draft.label.trim());
    const position = Number(draft.position);
    if (!Number.isInteger(position) || position < 1)
      errors.push(`${label}: order must be a whole number from 1.`);
    const target = decimalField(draft.targetValue, `${label} — Target`, errors);
    const low = decimalField(draft.rangeLow, `${label} — Range low`, errors);
    const high = decimalField(draft.rangeHigh, `${label} — Range high`, errors);
    if (draft.objective === 'target' && target === null)
      errors.push(`${label}: a target objective needs a target value.`);
    if (draft.objective !== 'target' && target !== null)
      errors.push(`${label}: only a target objective carries a target value.`);
    if (draft.objective === 'within_range') {
      if (low === null || high === null)
        errors.push(`${label}: a range objective needs both bounds.`);
      else if (compareDecimal(low, high) > 0)
        errors.push(`${label}: the range low must not exceed the high.`);
    } else if (low !== null || high !== null) {
      errors.push(`${label}: only a range objective carries bounds.`);
    }
    const built = buildSpec(draft.spec);
    if (!built.ok) errors.push(...built.errors.map((message) => `${label}: ${message}`));
    const specChanged =
      built.ok && (!draft.original || !sameSpec(built.spec, draft.original.active_spec.spec));
    if (specChanged) {
      const approvalError = rateAuthoringError(draft.spec, metrics);
      if (approvalError) errors.push(`${label}: ${approvalError}`);
      if (built.spec.output.dimensionless) errors.push(`${label}: ${DIMENSIONLESS_UNSUPPORTED}`);
    }
    const values: Record<string, unknown> = {
      label: draft.label.trim(),
      position,
      objective: draft.objective,
      target_value: target,
      range_low: low,
      range_high: high,
      is_primary: draft.isPrimary,
    };
    if (draft.original) {
      const previous = draft.original;
      const changes: Record<string, unknown> = {};
      for (const field of [
        'label',
        'position',
        'objective',
        'target_value',
        'range_low',
        'range_high',
        'is_primary',
      ] as const) {
        const oldValue = previous[field];
        if (values[field] !== (typeof oldValue === 'string' ? oldValue.trim() : oldValue))
          changes[field] = values[field];
      }
      if (specChanged) changes.spec = built.spec;
      if (!Object.keys(changes).length) return;
      rows.push({ id: previous.id, ...changes });
    } else {
      rows.push({
        ...values,
        analysis_scale: draft.analysisScale,
        spec: built.ok ? built.spec : undefined,
      });
    }
    labels.push(label);
  });
  if (active > RESPONSE_CAPACITY)
    errors.push(`At most ${RESPONSE_CAPACITY} responses can be active.`);
  if (active > 0 && primaries !== 1)
    errors.push(
      primaries === 0 ? 'Choose exactly one primary response.' : 'Only one response can be primary.'
    );
  if (errors.length) return { ok: false, errors };
  if (!rows.length) return { ok: true, body: null, labels };
  const parsed = ResponseBatchSchema.safeParse({ responses: rows });
  if (!parsed.success)
    return {
      ok: false,
      errors: parsed.error.issues.slice(0, 100).map((issue) => {
        const index = typeof issue.path[1] === 'number' ? issue.path[1] : null;
        return `${index === null ? 'Batch' : (labels[index] ?? `Row ${index + 1}`)}: ${issue.message}`;
      }),
    };
  return { ok: true, body: parsed.data, labels };
}
