import type {
  BalanceMethodOption,
  ScientificSpecV2Input,
  ScientificSpecV2Output,
} from '@/lib/api/endpoints/balance-methods';
import { BALANCE_ROLE_LABELS } from '@/lib/balance-role-labels';
import type { ClosureDraft } from './closure-drafts';
import {
  buildResponseInput,
  type ResponseInputDraft,
  responseInputDraft,
} from './response-spec-drafts';
import { buildInterval, finiteNumber } from './response-window-drafts';

type MassClosureCalculation = Extract<
  ScientificSpecV2Input['calculation'],
  { method: 'mass_closure:v1' }
>;
type Parameters = MassClosureCalculation['parameters'];
export const MASS_VOLUME_LABELS = {
  weight_over_density: 'Weight over density',
  measured: 'Measured volume',
};
export const DENSITY_FORMS = ['series', 'value', 'constant'] as const;
export const DENSITY_FORM_LABELS = {
  series: 'Measured series',
  value: 'Measured value',
  constant: 'Declared constant',
};

type SolutionDraft = { id: string; name: string; input?: ResponseInputDraft };
export type MassClosureDraft = Pick<ClosureDraft, 'gas' | 'absentGases'> & {
  volumeSource: keyof typeof MASS_VOLUME_LABELS | null;
  tare: string;
  densityForm: (typeof DENSITY_FORMS)[number] | null;
  density: string;
  densitySource: string;
  densityStart: string;
  densityEnd: string;
  solutions: SolutionDraft[];
};

export function massVolumeOptions(option: BalanceMethodOption) {
  return (option.volume_sources ?? []).filter(
    (
      source
    ): source is typeof source & { volume_source: NonNullable<MassClosureDraft['volumeSource']> } =>
      source.volume_source === 'measured' || source.volume_source === 'weight_over_density'
  );
}

export function massClosureDraft(spec?: ScientificSpecV2Output): MassClosureDraft {
  const parameters =
    spec?.calculation.method === 'mass_closure:v1' ? spec.calculation.parameters : undefined;
  const source = parameters?.volume_source;
  const density = parameters?.density;
  const value = density && 'g_per_l' in density ? density : null;
  const constant = density && 'constant' in density ? density : null;
  return {
    volumeSource: source === 'measured' || source === 'weight_over_density' ? source : null,
    tare: parameters?.tare_g == null ? '' : String(parameters.tare_g),
    densityForm: constant ? 'constant' : value ? 'value' : spec?.inputs.density ? 'series' : null,
    density: constant ? String(constant.constant) : value ? String(value.g_per_l) : '',
    densitySource: constant?.source ?? '',
    densityStart: value ? String(value.window.start_hours) : '',
    densityEnd: value ? String(value.window.end_hours) : '',
    solutions: Object.entries(spec?.solutions ?? {}).map(([name, input], index) => ({
      id: String(index),
      name,
      input: responseInputDraft(input),
    })),
    gas: spec?.gas,
    absentGases: spec?.absent_gases ?? [],
  };
}

function buildDensity(draft: MassClosureDraft, errors: string[]): Parameters['density'] {
  if (!draft.densityForm) errors.push('Choose a density form.');
  if (draft.densityForm !== 'value' && draft.densityForm !== 'constant') return;
  const density = finiteNumber(draft.density, 'Enter a finite density in g/L.', errors);
  if (density !== null && density <= 0) errors.push('Density must be greater than 0 g/L.');
  if (draft.densityForm === 'constant') {
    const source = draft.densitySource.trim();
    if (!source) errors.push('Enter the density source.');
    return density === null ? undefined : { constant: density, source };
  }
  const window = buildInterval(draft.densityStart, draft.densityEnd, errors, 'Density interval');
  if (density !== null && window) return { g_per_l: density, window };
}

export function buildMassClosureSpec(
  draft: MassClosureDraft,
  inputs: ScientificSpecV2Input['inputs'],
  gap: number,
  errors: string[]
) {
  const volume_source = draft.volumeSource;
  if (!volume_source) errors.push('Choose an independent volume source.');
  const tare =
    volume_source === 'weight_over_density'
      ? finiteNumber(draft.tare, 'Enter a finite tare in grams.', errors)
      : null;
  if (tare !== null && tare < 0) errors.push('Tare must be at least 0 g.');
  const density = buildDensity(draft, errors);
  for (const [role, gas] of [
    ['oxygen_uptake', 'oxygen'],
    ['carbon_dioxide_release', 'carbon_dioxide'],
  ] as const) {
    if (!inputs[role]) continue;
    if (draft.absentGases.includes(gas))
      errors.push(`${BALANCE_ROLE_LABELS[role]} is given and declared absent.`);
    if (draft.gas) errors.push(`${BALANCE_ROLE_LABELS[role]} is provided by the saved gas form.`);
  }
  const solutions = new Map<string, ReturnType<typeof buildResponseInput>>();
  const names = new Set<string>();
  for (const [index, solution] of draft.solutions.entries()) {
    const rowErrors: string[] = [];
    const name = solution.name.trim();
    const input = solution.input;
    if (!name) rowErrors.push('Enter a name.');
    if (name.includes('.')) rowErrors.push('Names cannot contain a dot.');
    if (names.has(name)) rowErrors.push('Names must be unique.');
    names.add(name);
    if (input?.metricId) solutions.set(name, buildResponseInput(input, rowErrors));
    else rowErrors.push('Choose a metric.');
    errors.push(...rowErrors.map((message) => `Solution ${index + 1}: ${message}`));
  }
  if (!volume_source || errors.length) return;
  return {
    calculation: {
      method: 'mass_closure:v1',
      parameters: {
        max_bracket_gap_hours: gap,
        volume_source,
        ...(tare === null ? {} : { tare_g: tare }),
        ...(volume_source === 'measured' ? { volume_reading: 'ungassed_volume' } : {}),
        ...(density ? { density } : {}),
      },
    } satisfies MassClosureCalculation,
    ...(solutions.size ? { solutions: Object.fromEntries(solutions) } : {}),
    ...(draft.absentGases.length ? { absent_gases: draft.absentGases } : {}),
    ...(draft.gas ? { gas: draft.gas } : {}),
  };
}
