import type { ResponseAuthoring } from '@/lib/api/endpoints/analysis-choices';
import type {
  BalanceMethodOption,
  ScientificSpecV2Input,
} from '@/lib/api/endpoints/balance-methods';
import type { ResponseBatch, ResponseDefinition } from '@/lib/api/endpoints/experiment-responses';
import { type ChangeReasonValue, toChangeReasonPayload } from '@/lib/change-reason';
import { compareDecimal } from '@/lib/compare-decimal';
import {
  type AnalysisScale,
  ResponseDecimalSchema,
  type ResponseObjective,
  responseBatchSchema,
  type ScientificSpecV1,
} from '@/lib/validation/experiment-responses.schema';
import {
  type BalanceDraft,
  balanceDraft,
  buildBalanceSpec,
  sameBalanceSpec,
} from './balance-drafts';
import type { ClosureCatalog } from './closure-drafts';
import type { PreparedBatch } from './design-drafts';
import {
  buildSpec,
  type MetricChoice,
  rateAuthoringError,
  type SpecDraft,
  sameSpec,
  specDraft,
} from './response-spec-drafts';
import { defaultEventTolerance, windowDraft } from './response-window-drafts';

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
const DEFINITION_FIELDS = [
  'label',
  'position',
  'objective',
  'target_value',
  'range_low',
  'range_high',
  'is_primary',
] as const;
const ResponseBatchSchema = responseBatchSchema<ScientificSpecV2Input>();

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
  quantity?: NonNullable<ResponseDefinition['quantity']>;
  spec: SpecDraft;
  balance: BalanceDraft | null;
  retire: boolean;
};

export function responseDraft(definition?: ResponseDefinition, position = 1): ResponseDraft {
  const spec = definition?.active_spec.spec;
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
    quantity: definition?.quantity ?? undefined,
    spec: specDraft(spec?.schema_version === 1 ? spec : undefined),
    balance: spec?.schema_version === 2 ? balanceDraft(spec) : null,
    retire: false,
  };
}

export function namedResponseDraft(
  template: ResponseAuthoring['templates'][number],
  tolerance: ResponseAuthoring['event_tolerance'],
  position: number
): ResponseDraft {
  const draft = responseDraft(undefined, position);
  return {
    ...draft,
    label: template.label,
    quantity: template.quantity,
    spec: {
      ...draft.spec,
      ...windowDraft(template.window),
      method: template.method,
      sourceKind: template.source_kind,
      titerBasis: template.titer_basis,
      eventSelection: template.selection,
      ...defaultEventTolerance(tolerance, template.source_kind),
      toleranceRule: template.tolerance_rule,
    },
  };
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

export function changedSpec(
  draft: ResponseDraft,
  metrics: readonly MetricChoice[],
  balanceMethods: readonly BalanceMethodOption[],
  closureCatalog: ClosureCatalog | undefined,
  errors: string[]
): ScientificSpecV1 | ScientificSpecV2Input | undefined {
  const original = draft.original?.active_spec.spec;
  if (draft.balance) {
    const unchecked = buildBalanceSpec(draft.balance, balanceMethods);
    if (unchecked.ok && original?.schema_version === 2 && sameBalanceSpec(original, unchecked.spec))
      return;
    const built = buildBalanceSpec(draft.balance, balanceMethods, closureCatalog);
    if (!built.ok) {
      errors.push(...built.errors);
      return;
    }
    const window = built.spec.selection?.window;
    if (window?.kind === 'event_span') {
      for (const boundary of [window.start, window.end]) checkEventAuthoring(boundary, errors);
    }
    return built.spec;
  }
  const built = buildSpec(draft.spec);
  if (!built.ok) {
    errors.push(...built.errors);
    return;
  }
  if (original?.schema_version === 1 && sameSpec(built.spec, original)) return;
  const approvalError = rateAuthoringError(draft.spec, metrics);
  if (approvalError) errors.push(approvalError);
  if (built.spec.output.dimensionless) errors.push(DIMENSIONLESS_UNSUPPORTED);
  const window = built.spec.selection.window;
  if (window.kind === 'event') checkEventAuthoring(window.event, errors);
  return built.spec;
}

function checkEventAuthoring(
  event: Extract<ScientificSpecV1['selection']['window'], { kind: 'event' }>['event'],
  errors: string[]
) {
  if (
    event.policy === 'explicit_per_run:v1' &&
    event.bindings.some((binding) => !binding.event_kind)
  )
    errors.push('Replace event bindings that have no recorded kind.');
}

export function hasExistingResponseMutation(
  drafts: readonly ResponseDraft[],
  metrics: readonly MetricChoice[] = [],
  balanceMethods: readonly BalanceMethodOption[] = [],
  closureCatalog?: ClosureCatalog
): boolean {
  return drafts.some((draft) => {
    if (!draft.original) return false;
    if (draft.retire) return true;
    const previous = draft.original;
    if (
      draft.label.trim() !== previous.label.trim() ||
      Number(draft.position) !== previous.position ||
      draft.objective !== previous.objective ||
      draft.isPrimary !== previous.is_primary ||
      (draft.targetValue.trim() || null) !== (previous.target_value?.trim() ?? null) ||
      (draft.rangeLow.trim() || null) !== (previous.range_low?.trim() ?? null) ||
      (draft.rangeHigh.trim() || null) !== (previous.range_high?.trim() ?? null)
    ) {
      return true;
    }
    const specErrors: string[] = [];
    return Boolean(changedSpec(draft, metrics, balanceMethods, closureCatalog, specErrors));
  });
}

/**
 * Lists the drafted responses that have changed or retired since the draft was opened.
 * `latest` must hold every active response and no retired one.
 *
 * Every draft counts, edited or not, because each stays editable from its original values once
 * the latest revision is accepted.
 */
export function responseContextChanges(
  drafts: readonly ResponseDraft[],
  latest: readonly ResponseDefinition[]
): string[] {
  return drafts.flatMap(({ original }) => {
    if (!original) return [];
    const current = latest.find((row) => row.id === original.id);
    if (!current) return [`${original.label} was retired.`];
    return current.active_spec.id === original.active_spec.id &&
      DEFINITION_FIELDS.every((field) => current[field] === original[field])
      ? []
      : [`The definition of ${original.label} changed.`];
  });
}

/**
 * The atomic batch: changed definition fields only, explicit null to clear a target or range,
 * and a spec only when its effective content differs so a context-only edit keeps the version.
 */
export function prepareResponses(
  drafts: ResponseDraft[],
  untouchedActive: readonly ResponseDefinition[],
  metrics: readonly MetricChoice[] = [],
  balanceMethods: readonly BalanceMethodOption[] = [],
  closureCatalog?: ClosureCatalog,
  changeReason?: ChangeReasonValue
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
    const specErrors: string[] = [];
    const spec = changedSpec(draft, metrics, balanceMethods, closureCatalog, specErrors);
    errors.push(...specErrors.map((message) => `${label}: ${message}`));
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
      for (const field of DEFINITION_FIELDS) {
        const oldValue = previous[field];
        if (values[field] !== (typeof oldValue === 'string' ? oldValue.trim() : oldValue))
          changes[field] = values[field];
      }
      if (spec) changes.spec = spec;
      if (!Object.keys(changes).length) return;
      rows.push({ id: previous.id, ...changes });
    } else {
      rows.push({
        ...values,
        analysis_scale: draft.analysisScale,
        ...(draft.quantity ? { quantity: draft.quantity } : {}),
        spec,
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
  const reasonPayload = changeReason ? toChangeReasonPayload(changeReason) : {};
  const parsed = ResponseBatchSchema.safeParse({ responses: rows, ...reasonPayload });
  if (!parsed.success)
    return {
      ok: false,
      errors: parsed.error.issues.slice(0, 100).map((issue) => {
        const index =
          issue.path[0] === 'responses' && typeof issue.path[1] === 'number' ? issue.path[1] : null;
        return index === null
          ? issue.message
          : `${labels[index] ?? `Row ${index + 1}`}: ${issue.message}`;
      }),
    };
  return { ok: true, body: parsed.data, labels };
}
