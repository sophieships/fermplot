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
  massVolumeOptions,
} from './mass-closure-drafts';
import {
  buildResponseInput,
  type ResponseInputDraft,
  responseInputDraft,
} from './response-spec-drafts';
import { buildWindow, hours, type WindowDraft, windowDraft } from './response-window-drafts';

type AmountMethod = components['schemas']['BalanceCalculation']['method'];

export type BalanceDraft = WindowDraft & {
  method: BalanceMethodOption['method'] | null;
  maxBracketGapHours: string;
  includeSuspect: boolean;
  inputs: Partial<Record<BalanceRole, ResponseInputDraft>>;
  closure: ClosureDraft | null;
  massClosure: MassClosureDraft | null;
};

export function balanceDraft(spec?: ScientificSpecV2Output): BalanceDraft {
  const inputs: BalanceDraft['inputs'] = {};
  for (const [role, input] of Object.entries(spec?.inputs ?? {}))
    if (isBalanceRole(role)) inputs[role] = responseInputDraft(input);
  return {
    method: spec?.calculation.method ?? null,
    maxBracketGapHours: spec ? String(spec.calculation.parameters.max_bracket_gap_hours) : '',
    includeSuspect: spec?.selection.quality.includes('suspect') ?? false,
    inputs,
    closure: spec?.calculation.method === 'closure:v1' ? closureDraft(spec) : null,
    massClosure: spec?.calculation.method === 'mass_closure:v1' ? massClosureDraft(spec) : null,
    ...windowDraft(spec?.selection.window),
  };
}

export function changeBalanceMethod(
  draft: BalanceDraft,
  option: BalanceMethodOption
): BalanceDraft {
  const inputs: BalanceDraft['inputs'] = {};
  for (const { role } of option.roles) if (draft.inputs[role]) inputs[role] = draft.inputs[role];
  return {
    ...draft,
    method: option.method,
    inputs,
    closure: option.method === 'closure:v1' ? (draft.closure ?? closureDraft()) : null,
    massClosure:
      option.method === 'mass_closure:v1' ? (draft.massClosure ?? massClosureDraft()) : null,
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
  const window = buildWindow(draft, errors);
  if (window.kind === 'event')
    return { ok: false, errors: [...errors, 'Choose a window for a balance.'] };

  const mass = draft.massClosure;
  const source =
    mass &&
    massVolumeOptions(option).find(({ volume_source }) => volume_source === mass.volumeSource);
  const densityRole = mass?.densityForm === 'series' && source ? source.density_role : null;
  const roles = [
    ...option.roles,
    ...(source ? source.roles : []),
    ...(densityRole ? [densityRole] : []),
  ];
  if (mass?.volumeSource && !source) errors.push('Choose an available volume source.');
  if (source && mass?.densityForm === 'series' && !densityRole)
    errors.push('Choose an available density form.');
  const inputs: ScientificSpecV2Input['inputs'] = {};
  const supplied = new Set<BalanceRole>();
  for (const { role, stands_in_for } of roles) {
    const input = draft.inputs[role];
    if (!input?.metricId || (role === 'volume' && !mass)) continue;
    const inputErrors: string[] = [];
    inputs[role] = buildResponseInput(input, inputErrors);
    errors.push(...inputErrors.map((message) => `${BALANCE_ROLE_LABELS[role]}: ${message}`));
    supplied.add(role);
    if (stands_in_for) supplied.add(stands_in_for);
  }
  for (const { role, required } of roles)
    if (required && !supplied.has(role))
      errors.push(`${BALANCE_ROLE_LABELS[role]}: choose a metric.`);
  const closure = mass
    ? buildMassClosureSpec(mass, inputs, gap ?? 0, errors)
    : draft.closure && buildClosureSpec(draft.closure, gap ?? 0, errors, closureCatalog);
  if (errors.length || gap === null) return { ok: false, errors };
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
      ...(closure ?? {
        calculation: {
          method: option.method as AmountMethod,
          parameters: { max_bracket_gap_hours: gap },
        },
      }),
    },
  };
}

export function sameBalanceSpec(
  stored: ScientificSpecV2Output,
  built: ScientificSpecV2Input
): boolean {
  return sortedJson(stored) === sortedJson(built);
}
