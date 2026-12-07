import type {
  ResponseDefinition,
  ScalarResponseDefinition,
} from '@/lib/api/endpoints/experiment-responses';
import {
  type AnalysisScale,
  type ResponseBatch,
  ResponseBatchSchema,
  ResponseDecimalSchema,
  type ResponseObjective,
} from '@/lib/validation/experiment-responses.schema';
import type { PreparedBatch } from './design-drafts';
import {
  buildSpec,
  type MetricChoice,
  rateAuthoringError,
  type SpecDraft,
  sameSpec,
  specDraft,
} from './response-spec-drafts';
import { eventToleranceHours } from './response-window-drafts';

export const RESPONSE_CAPACITY = 12;
export const RESPONSE_PAGE_SIZE = 20;
export const DIMENSIONLESS_UNSUPPORTED =
  'No approved plan covers a dimensionless value. Choose a unit.';

export const OBJECTIVE_LABELS: Record<ResponseObjective, string> = {
  descriptive: 'Descriptive',
  maximize: 'Maximize',
  minimize: 'Minimize',
  target: 'Target value',
  within_range: 'Within range',
};
export const SCALE_LABELS: Record<AnalysisScale, string> = { raw: 'Raw', log: 'Log' };

export type ResponseDraft = {
  key: string;
  original?: ScalarResponseDefinition;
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

export function responseDraft(definition?: ScalarResponseDefinition, position = 1): ResponseDraft {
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

export function harvestTiterDraft(position: number): ResponseDraft {
  const draft = responseDraft(undefined, position);
  return {
    ...draft,
    label: 'Harvest titer',
    spec: {
      ...draft.spec,
      method: 'event_value:v1',
      sourceKind: 'assay_results',
      titerBasis: 'concentration',
      windowKind: 'event',
      event: { ...draft.spec.event, kind: 'final_harvest' },
      eventSelection: 'prior',
      defaultTolerance: true,
      toleranceHours: eventToleranceHours('assay_results'),
    },
  };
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
      const window = built.spec.selection.window;
      if (window.kind === 'event') {
        if (window.event.policy === 'unique_event_type:v1')
          errors.push(`${label}: choose an event kind to change this specification.`);
        if (
          window.event.policy === 'explicit_per_run:v1' &&
          window.event.bindings.some((binding) => !binding.event_kind)
        )
          errors.push(`${label}: replace event bindings that have no recorded kind.`);
      }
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
