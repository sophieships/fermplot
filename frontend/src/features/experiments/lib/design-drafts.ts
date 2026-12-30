import { z } from 'zod';
import type {
  Condition,
  DesignCatalogUnit,
  Factor,
  PlannedUnit,
} from '@/lib/api/endpoints/experiment-design';
import {
  type ConditionBatch,
  ConditionBatchSchema,
  type ConditionKind,
  type FactorBatch,
  FactorBatchSchema,
  type UnitBatch,
  UnitBatchSchema,
} from '@/lib/validation/experiment-design.schema';
import {
  designFieldLabels,
  factorUnitLabel,
  hasKnownFactorKind,
  nonblank,
  plannedUnitLabel,
} from './design-utils';

export type FactorDraft = {
  key: string;
  original?: Factor;
  name: string;
  kind: string;
  position: string;
  unitChoice: string;
  levels: string;
  retire: boolean;
};
export type UnitDraft = {
  key: string;
  original?: PlannedUnit;
  label: string;
  position: string;
  sample_role: string;
  design_role: string;
  replicate_kind: string;
  block_label: string;
  whole_plot_label: string;
  replicate_group: string;
  placement: string;
  note: string;
  retire: boolean;
};
export type ConditionDraft = {
  factor: Factor;
  original?: Condition;
  value: string;
  provenance: string;
  reason: string;
  useCurrentDefinition: boolean;
};
export type PreparedBatch<T> =
  | { ok: true; body: T | null; labels: string[] }
  | { ok: false; errors: string[] };

export function factorDraft(factor?: Factor, position = 1): FactorDraft {
  return {
    key: factor?.id ?? crypto.randomUUID(),
    original: factor,
    name: factor?.name ?? '',
    kind: factor?.kind ?? '',
    position: String(factor?.position ?? position),
    unitChoice: factor?.active_version.dimensionless
      ? 'dimensionless'
      : (factor?.active_version.unit_id ?? ''),
    levels: factor?.active_version.levels?.join('\n') ?? '',
    retire: false,
  };
}
export function unitDraft(unit?: PlannedUnit, position = 1): UnitDraft {
  return {
    key: unit?.id ?? crypto.randomUUID(),
    original: unit,
    label: unit?.label ?? '',
    position: String(unit?.position ?? position),
    sample_role: unit?.sample_role ?? '',
    design_role: unit?.design_role ?? 'unspecified',
    replicate_kind: unit?.replicate_kind ?? 'unspecified',
    block_label: unit?.block_label ?? '',
    whole_plot_label: unit?.whole_plot_label ?? '',
    replicate_group: unit?.replicate_group ?? '',
    placement: unit?.placement ?? '',
    note: unit?.note ?? '',
    retire: false,
  };
}
export function conditionDraft(
  factor: Factor,
  kind: ConditionKind,
  assignments: readonly Condition[]
): ConditionDraft {
  const original = assignments.find((item) => item.factor_id === factor.id && item.kind === kind);
  return {
    factor,
    original,
    value: original?.value_numeric ?? original?.value_categorical ?? '',
    provenance: original?.provenance ?? '',
    reason: '',
    useCurrentDefinition: false,
  };
}
/**
 * Lists how the factors, planned unit and run that condition drafts were entered against have
 * changed. `latest.factors` must hold every active factor and no retired one.
 *
 * Every draft counts, edited or not, because each stays editable under its original unit label
 * once the latest revision is accepted.
 */
export function conditionContextChanges(
  drafts: readonly ConditionDraft[],
  runId: PlannedUnit['current_run_id'] | undefined,
  latest: { factors: readonly Factor[]; unit?: PlannedUnit },
  units: readonly DesignCatalogUnit[]
): string[] {
  const changes = drafts.flatMap(({ factor }) => {
    const current = latest.factors.find((item) => item.id === factor.id);
    if (!current) return [`${factor.name} was retired.`];
    if (current.active_version.id === factor.active_version.id) return [];
    const before = factorUnitLabel(factor.active_version, units),
      after = factorUnitLabel(current.active_version, units);
    return before === after
      ? [`The definition of ${factor.name} changed.`]
      : [`The unit of ${factor.name} changed from ${before} to ${after}.`];
  });
  if (!latest.unit) changes.push('The planned unit is no longer available.');
  else if (latest.unit.retired_at) changes.push(`${plannedUnitLabel(latest.unit)} was retired.`);
  else if (latest.unit.current_run_id !== runId)
    changes.push(`The run assigned to ${plannedUnitLabel(latest.unit)} changed.`);
  return changes;
}
function diagnostics(error: z.ZodError, labels: string[]): string[] {
  return error.issues.slice(0, 100).map((issue) => {
    const index = typeof issue.path[1] === 'number' ? issue.path[1] : null;
    const field = typeof issue.path[2] === 'string' ? designFieldLabels[issue.path[2]] : null;
    return `${index === null ? 'Batch' : (labels[index] ?? `Row ${index + 1}`)}${field ? ` — ${field}` : ''}: ${issue.message}`;
  });
}
function changedFields(
  values: Record<string, unknown>,
  previous: Record<string, unknown>
): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(values).filter(
      ([field, value]) => JSON.stringify(value) !== JSON.stringify(previous[field])
    )
  );
}
export function prepareFactors(drafts: FactorDraft[]): PreparedBatch<FactorBatch> {
  const factors: Record<string, unknown>[] = [],
    labels: string[] = [],
    errors: string[] = [];
  drafts.forEach((draft, index) => {
    const label = draft.name.trim() || `Factor row ${index + 1}`;
    if (draft.original && !hasKnownFactorKind(draft.original)) {
      errors.push(`${label}: Unknown factor type`);
      return;
    }
    if (draft.retire && draft.original) {
      factors.push({ id: draft.original.id, retire: true });
      labels.push(label);
      return;
    }
    const kind = draft.original?.kind ?? draft.kind;
    if (kind === 'numeric' && !draft.unitChoice)
      errors.push(`${label}: Choose a canonical unit or explicitly choose dimensionless.`);
    const values = {
      name: draft.name.trim(),
      position: Number(draft.position),
      unit_id:
        kind === 'numeric' && draft.unitChoice !== 'dimensionless'
          ? draft.unitChoice || null
          : null,
      dimensionless: kind === 'numeric' && draft.unitChoice === 'dimensionless',
      levels:
        kind === 'categorical'
          ? draft.levels
              .trim()
              .split(/\r?\n/)
              .map((value) => value.trim())
          : null,
    };
    if (draft.original) {
      const previous = { ...draft.original.active_version, position: draft.original.position };
      const changes = changedFields(values, previous);
      if (!Object.keys(changes).length) return;
      factors.push({ id: draft.original.id, ...changes });
    } else factors.push({ ...values, kind });
    labels.push(label);
  });
  if (errors.length) return { ok: false, errors };
  if (!factors.length) return { ok: true, body: null, labels };
  const parsed = FactorBatchSchema.safeParse({ factors });
  return parsed.success
    ? { ok: true, body: parsed.data, labels }
    : { ok: false, errors: diagnostics(parsed.error, labels) };
}
export function prepareUnits(drafts: UnitDraft[]): PreparedBatch<UnitBatch> {
  const units: Record<string, unknown>[] = [],
    labels: string[] = [];
  drafts.forEach((draft, index) => {
    const label =
      draft.label.trim() ||
      (draft.original ? plannedUnitLabel(draft.original) : `Unit row ${index + 1}`);
    if (draft.retire && draft.original) {
      units.push({ id: draft.original.id, retire: true });
      labels.push(label);
      return;
    }
    const values = {
      label: nonblank(draft.label),
      position: Number(draft.position),
      sample_role: draft.sample_role,
      design_role: draft.design_role,
      replicate_kind: draft.replicate_kind,
      block_label: nonblank(draft.block_label),
      ...((draft.whole_plot_label.trim() || draft.original?.whole_plot_label) && {
        whole_plot_label: nonblank(draft.whole_plot_label),
      }),
      replicate_group: nonblank(draft.replicate_group),
      placement: nonblank(draft.placement),
      note: nonblank(draft.note),
    };
    if (draft.original) {
      const changes = changedFields(values, draft.original);
      if (!Object.keys(changes).length) return;
      units.push({ id: draft.original.id, ...changes });
    } else units.push(values);
    labels.push(label);
  });
  if (!units.length) return { ok: true, body: null, labels };
  const parsed = UnitBatchSchema.safeParse({ units });
  return parsed.success
    ? { ok: true, body: parsed.data, labels }
    : { ok: false, errors: diagnostics(parsed.error, labels) };
}
export function prepareConditions(
  unitId: string,
  kind: ConditionKind,
  drafts: ConditionDraft[]
): PreparedBatch<ConditionBatch> {
  const assignments: Record<string, unknown>[] = [],
    labels: string[] = [],
    errors: string[] = [];
  for (const draft of drafts) {
    const label = `${draft.factor.name} — ${kind}`;
    if (!hasKnownFactorKind(draft.factor)) {
      errors.push(`${label}: Unknown factor type`);
      continue;
    }
    const value = draft.value.trim(),
      provenance = draft.provenance.trim(),
      reason = draft.reason.trim();
    const previousValue = draft.original?.value_numeric ?? draft.original?.value_categorical ?? '';
    if (
      value === previousValue &&
      (kind === 'planned' || provenance === (draft.original?.provenance ?? '')) &&
      !reason &&
      !draft.useCurrentDefinition
    )
      continue;
    if (!value && !draft.original) continue;
    if (kind === 'recorded' && draft.original && !reason)
      errors.push(`${label}: Explain the correction or clearing of recorded evidence.`);
    if (
      value &&
      draft.factor.kind === 'categorical' &&
      !draft.factor.active_version.levels?.includes(value)
    )
      errors.push(`${label}: Choose a level declared in the current factor definition.`);
    assignments.push({
      unit_id: unitId,
      factor_id: draft.factor.id,
      kind,
      ...(value
        ? {
            [draft.factor.kind === 'numeric' ? 'value_numeric' : 'value_categorical']: value,
            ...(kind === 'recorded' ? { provenance, ...(reason ? { reason } : {}) } : {}),
          }
        : { clear: true, ...(kind === 'recorded' && reason ? { reason } : {}) }),
    });
    labels.push(label);
  }
  if (errors.length) return { ok: false, errors };
  if (!assignments.length) return { ok: true, body: null, labels };
  const parsed = ConditionBatchSchema.safeParse({ assignments });
  return parsed.success
    ? { ok: true, body: parsed.data, labels }
    : { ok: false, errors: diagnostics(parsed.error, labels) };
}
