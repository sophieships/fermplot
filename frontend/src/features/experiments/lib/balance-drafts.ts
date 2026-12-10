import type {
  BalanceMethodOption,
  ScientificSpecV2Input,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import type { components } from '@/lib/api/generated/openapi';
import { BALANCE_ROLE_LABELS, type BalanceRole, isBalanceRole } from '@/lib/balance-role-labels';
import { sortedJson } from '@/lib/sorted-json';
import {
  buildClosureSpec,
  type ClosureCatalog,
  type ClosureDraft,
  closureDraft,
} from './closure-drafts';
import {
  buildMassClosureSpec,
  type MassClosureDraft,
  massClosureDraft,
} from './mass-closure-drafts';
import {
  buildResponseInput,
  type ResponseInputDraft,
  responseInputDraft,
} from './response-spec-drafts';
import { buildWindow, hours, type WindowDraft, windowDraft } from './response-window-drafts';

type AmountMethod = components['schemas']['BalanceCalculation']['method'];
type ProductivityVariant = components['schemas']['ProductivityParameters']['variant'];
type ProductMatrix = NonNullable<
  components['schemas']['ProductivityCalculation']['product_matrix']
>;
type SpecificRateDirection = components['schemas']['SpecificRateParameters']['direction'];

export const PRODUCTIVITY_VARIANTS: Record<ProductivityVariant, string> = {
  final_pre_harvest: 'Volumetric productivity (final pre-harvest volume)',
  culture_average: 'Volumetric productivity, culture average',
  production_phase: 'Volumetric productivity, production phase',
  whole_cycle: 'Volumetric productivity, whole cycle',
};

export type BalanceDraft = WindowDraft & {
  method: BalanceMethodOption['method'] | null;
  maxBracketGapHours: string;
  includeSuspect: boolean;
  direction: SpecificRateDirection | null;
  productivityVariant: ProductivityVariant;
  turnaroundHours: string;
  productMatrix: ProductMatrix;
  inputs: Partial<Record<BalanceRole, ResponseInputDraft>>;
  closure: ClosureDraft | null;
  massClosure: MassClosureDraft | null;
};

export function balanceDraft(spec?: ScientificSpecV2Output): BalanceDraft {
  const inputs: BalanceDraft['inputs'] = {};
  for (const [role, input] of Object.entries(spec?.inputs ?? {}))
    if (isBalanceRole(role)) inputs[role] = responseInputDraft(input);
  const parameters = spec?.calculation.parameters;
  return {
    method: spec?.calculation.method ?? null,
    maxBracketGapHours: spec ? String(spec.calculation.parameters.max_bracket_gap_hours) : '',
    includeSuspect: spec?.selection.quality.includes('suspect') ?? false,
    direction: parameters && 'direction' in parameters ? parameters.direction : null,
    productivityVariant:
      parameters && 'variant' in parameters ? parameters.variant : 'final_pre_harvest',
    turnaroundHours:
      parameters && 'turnaround_hours' in parameters
        ? String(parameters.turnaround_hours ?? '')
        : '',
    productMatrix:
      spec?.calculation.method === 'volumetric_productivity:v1'
        ? (spec.calculation.product_matrix ?? 'broth')
        : 'broth',
    inputs,
    closure: spec?.calculation.method === 'closure:v1' ? closureDraft(spec) : null,
    massClosure: spec?.calculation.method === 'mass_closure:v1' ? massClosureDraft(spec) : null,
    ...windowDraft(spec?.selection.window),
  };
}

export function changeBalanceMethod(
  draft: BalanceDraft,
  option: BalanceMethodOption,
  cohortHasGasSources: boolean
): BalanceDraft {
  const inputs: BalanceDraft['inputs'] = {};
  for (const { role } of option.roles) if (draft.inputs[role]) inputs[role] = draft.inputs[role];
  const gas = cohortHasGasSources ? { form: 'from_run_declaration' as const } : undefined;
  return {
    ...draft,
    method: option.method,
    inputs,
    ...(option.family === 'productivity' &&
      changeProductivityVariant(draft, draft.productivityVariant)),
    closure: option.method === 'closure:v1' ? (draft.closure ?? { ...closureDraft(), gas }) : null,
    massClosure:
      option.method === 'mass_closure:v1'
        ? (draft.massClosure ?? { ...massClosureDraft(), gas })
        : null,
  };
}

export function changeProductivityVariant(draft: BalanceDraft, variant: ProductivityVariant) {
  const phase = variant === 'production_phase';
  return {
    productivityVariant: variant,
    windowKind: phase ? ('event_span' as const) : ('all' as const),
    endEvent:
      phase && !draft.endEvent.kind && !draft.endEvent.bindings.length
        ? { ...draft.endEvent, kind: 'final_harvest', policy: 'unique_event_kind:v1' as const }
        : draft.endEvent,
  };
}

export function buildBalanceSpec(
  draft: BalanceDraft,
  options: readonly BalanceMethodOption[],
  closureCatalog?: ClosureCatalog
): { ok: true; spec: ScientificSpecV2Input } | { ok: false; errors: string[] } {
  const option = options.find(({ method }) => method === draft.method);
  if (!option) return { ok: false, errors: ['Choose an available balance method.'] };

  const errors: string[] = [];
  const gap = hours(draft.maxBracketGapHours, 'Maximum bracket gap', errors);
  if (gap !== null && gap < 0) errors.push('Maximum bracket gap must be at least 0 hours.');
  const productivity = option.family === 'productivity';
  const wholeCycle = productivity && draft.productivityVariant === 'whole_cycle';
  const turnaround = wholeCycle ? hours(draft.turnaroundHours, 'Turnaround', errors) : null;
  if (turnaround !== null && turnaround < 0) errors.push('Turnaround must be at least 0 hours.');
  const window = buildWindow(
    productivity
      ? { ...draft, ...changeProductivityVariant(draft, draft.productivityVariant) }
      : draft,
    errors
  );
  if (window.kind === 'event')
    return { ok: false, errors: [...errors, 'Choose a window for a balance.'] };

  const mass = draft.massClosure;
  const inputs: ScientificSpecV2Input['inputs'] = {};
  const supplied = new Set<BalanceRole>();
  for (const { role, stands_in_for } of option.roles) {
    const input = draft.inputs[role];
    if (!input?.metricId) continue;
    const inputErrors: string[] = [];
    inputs[role] = buildResponseInput(input, inputErrors);
    errors.push(...inputErrors.map((message) => `${BALANCE_ROLE_LABELS[role]}: ${message}`));
    supplied.add(role);
    if (stands_in_for) supplied.add(stands_in_for);
  }
  for (const { role, required } of option.roles)
    if (required && !supplied.has(role))
      errors.push(`${BALANCE_ROLE_LABELS[role]}: choose a metric.`);
  const closure = mass
    ? buildMassClosureSpec(mass, inputs, gap ?? 0, errors)
    : draft.closure && buildClosureSpec(draft.closure, gap ?? 0, errors, closureCatalog);
  const method = option.method;
  const specific = method === 'specific_rate:v1' || method === 'mean_specific_rate:v1';
  if (specific && !draft.direction) errors.push('Choose formation or consumption.');
  if (errors.length || gap === null) return { ok: false, errors };
  const calculation =
    method === 'volumetric_productivity:v1'
      ? {
          method,
          ...(draft.productMatrix !== 'broth' && { product_matrix: draft.productMatrix }),
          parameters: {
            max_bracket_gap_hours: gap,
            variant: draft.productivityVariant,
            ...(turnaround !== null && { turnaround_hours: turnaround }),
          },
        }
      : specific && draft.direction
        ? { method, parameters: { max_bracket_gap_hours: gap, direction: draft.direction } }
        : { method: method as AmountMethod, parameters: { max_bracket_gap_hours: gap } };
  return {
    ok: true,
    spec: {
      schema_version: 2,
      inputs,
      selection: {
        window,
        quality: draft.includeSuspect ? ['good', 'suspect'] : ['good'],
        missing_policy: 'no_result_with_reason',
      },
      ...(closure ?? { calculation }),
    },
  };
}

export function sameBalanceSpec(
  stored: ScientificSpecV2Output,
  built: ScientificSpecV2Input
): boolean {
  return sortedJson(stored) === sortedJson(built);
}
