import type {
  ScientificSpecV2Input,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import { BALANCE_ROLE_LABELS } from '@/lib/balance-role-labels';
import type { ClosureDraft } from './closure-drafts';

type MassClosureCalculation = Extract<
  ScientificSpecV2Input['calculation'],
  { method: 'mass_closure:v1' }
>;
export type MassClosureDraft = Pick<ClosureDraft, 'gas' | 'absentGases'>;

export function massClosureDraft(spec?: ScientificSpecV2Output): MassClosureDraft {
  return { gas: spec?.gas, absentGases: spec?.absent_gases ?? [] };
}

export function buildMassClosureSpec(
  draft: MassClosureDraft,
  inputs: ScientificSpecV2Input['inputs'],
  gap: number,
  errors: string[]
) {
  for (const [role, gas] of [
    ['oxygen_uptake', 'oxygen'],
    ['carbon_dioxide_release', 'carbon_dioxide'],
  ] as const) {
    if (!inputs[role]) continue;
    if (draft.absentGases.includes(gas))
      errors.push(`${BALANCE_ROLE_LABELS[role]} is given and declared absent.`);
    if (draft.gas) errors.push(`${BALANCE_ROLE_LABELS[role]} is provided by the saved gas form.`);
  }
  return {
    calculation: {
      method: 'mass_closure:v1',
      parameters: { max_bracket_gap_hours: gap },
    } satisfies MassClosureCalculation,
    ...(draft.absentGases.length ? { absent_gases: draft.absentGases } : {}),
    ...(draft.gas ? { gas: draft.gas } : {}),
  };
}
