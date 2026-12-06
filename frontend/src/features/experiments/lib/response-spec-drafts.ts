import { sortedJson } from '@/lib/sorted-json';
import {
  type EventSelection,
  type EventSelector,
  type MethodName,
  type RateChoice,
  RateFitSchema,
  type ScientificSpecV1,
  ScientificSpecV1Schema,
  type SourceKind,
  TiterBasisSchema,
} from '@/lib/validation/experiment-responses.schema';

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

export function eventToleranceHours(source: SourceKind, metricCode?: string): string {
  if (source === 'assay_results') return '4';
  return String(['do', 'ph', 'temperature'].includes(metricCode ?? '') ? 1 / 6 : 1);
}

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

export type BindingDraft = { run_id: string; instance_id: string; event_kind?: string };
export type WindowKind = ScientificSpecV1['selection']['window']['kind'];

export type EventSelectorDraft = {
  policy: EventSelector['policy'];
  kind: string;
  legacyType?: string;
  bindings: BindingDraft[];
};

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
  event: EventSelectorDraft;
  startEvent: EventSelectorDraft;
  endEvent: EventSelectorDraft;
  includeSuspect: boolean;
  eventSelection: EventSelection;
  toleranceHours: string;
  defaultTolerance: boolean;
  titerBasis: TiterBasis | '';
  densityKgPerL: string;
  outputChoice: string;
  rateFit: string;
  inputBasisChoice: string;
};

function eventSelectorDraft(selector?: EventSelector): EventSelectorDraft {
  return {
    policy: selector?.policy ?? 'unique_event_kind:v1',
    kind: selector?.policy === 'unique_event_kind:v1' ? selector.event_kind : '',
    legacyType: selector?.policy === 'unique_event_type:v1' ? selector.event_type : undefined,
    bindings:
      selector?.policy === 'explicit_per_run:v1'
        ? selector.bindings.map((row) => ({
            run_id: row.run_id,
            instance_id: row.event_id,
            event_kind: row.event_kind ?? undefined,
          }))
        : [],
  };
}

function buildEventSelector(
  draft: EventSelectorDraft,
  label: string,
  errors: string[]
): EventSelector {
  if (draft.policy === 'unique_event_kind:v1') {
    if (!draft.kind) errors.push(`Choose a kind for the ${label}.`);
    return { policy: draft.policy, event_kind: draft.kind };
  }
  if (draft.policy === 'unique_event_type:v1' && draft.legacyType) {
    return { policy: draft.policy, event_type: draft.legacyType };
  }
  if (!draft.bindings.length) errors.push(`Bind at least one run to the ${label}.`);
  return {
    policy: 'explicit_per_run:v1',
    bindings: draft.bindings.map((row) => ({
      run_id: row.run_id,
      event_id: row.instance_id,
      ...(row.event_kind ? { event_kind: row.event_kind } : {}),
    })),
  };
}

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
    event: eventSelectorDraft(event),
    startEvent: eventSelectorDraft(window?.kind === 'event_span' ? window.start : undefined),
    endEvent: eventSelectorDraft(window?.kind === 'event_span' ? window.end : undefined),
    includeSuspect: spec?.selection.quality.includes('suspect') ?? false,
    eventSelection: parameters?.selection ?? 'nearest',
    defaultTolerance: parameters?.tolerance_rule != null,
    titerBasis: spec?.input.titer_basis ?? '',
    densityKgPerL: numberText(spec?.input.density_kg_per_l ?? undefined),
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
    window = { kind: 'event', event: buildEventSelector(draft.event, 'event', errors) };
  } else if (draft.windowKind === 'event_span') {
    window = {
      kind: 'event_span',
      start: buildEventSelector(draft.startEvent, 'start event', errors),
      end: buildEventSelector(draft.endEvent, 'end event', errors),
    };
  }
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
        ...(draft.defaultTolerance && draft.eventSelection !== 'exact'
          ? { tolerance_rule: 'event_value_tolerance_by_source:v1' as const }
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
      ...(draft.titerBasis ? { titer_basis: TiterBasisSchema.parse(draft.titerBasis) } : {}),
      ...(density === undefined ? {} : { density_kg_per_l: density }),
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

export function sameSpec(a: ScientificSpecV1, original: ScientificSpecV1): boolean {
  const normalized = ScientificSpecV1Schema.safeParse(original);
  return normalized.success && sortedJson(a) === sortedJson(normalized.data);
}
