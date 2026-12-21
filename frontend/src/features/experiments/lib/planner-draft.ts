import type { DesignProposalRequest } from '@/lib/api/endpoints/design-planner';
import type { AnalysisPlanRead } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { Factor } from '@/lib/api/endpoints/experiment-design';
import { scaledConditionDecimal } from '@/lib/validation/experiment-design.schema';
import type { PlanResponse } from './analysis-plan-display';
import { nonblank, UNIT_CAPACITY } from './design-utils';
import { termLabel } from './effects-display';

type Model = NonNullable<DesignProposalRequest['model']>;
export type PlannerDraft = {
  factors: { factor_id: string; low: string; high: string; step: string }[];
  model: Model;
  interaction: string;
  term: string;
  response: PlanResponse | undefined;
  change: string;
  noise: string;
  count: string | null;
  centers: string | null;
  capacity: string | null;
  reserve: string;
  seed: string;
  placement: NonNullable<DesignProposalRequest['placement']>;
};

export function initialDraft(factors: Factor[], plan: AnalysisPlanRead): PlannerDraft {
  const model = plan.current?.document.effects_model ?? plan.effects_model_suggestion?.model;
  const supported =
    factors.length <= 6 && (factors.length > 1 || model !== 'two_factor_interactions');
  return {
    factors: factors.map(({ id }) => ({ factor_id: id, low: '', high: '', step: '' })),
    model: (supported && model) || 'main_effects',
    interaction: '',
    term: factors[0].id,
    response: plan.response_options.find((item) => !item.retired),
    noise: '',
    change: '',
    count: null,
    centers: null,
    capacity: null,
    reserve: '0',
    seed: '1',
    placement: 'random',
  };
}

export function plannerResponseLabel(response: PlanResponse | undefined) {
  if (!response) return 'Assumed response on the analysis scale';
  const unit = response.unit_symbol ? ` (${response.unit_symbol})` : '';
  return `${response.label}${unit} · ${response.scale === 'log' ? 'natural log' : 'raw'} scale`;
}

export function plannerTermLabel(ids: string[], factors: Factor[]) {
  return termLabel(ids.map((id) => factors.find((factor) => factor.id === id)!.name));
}

export function plannerTerms(factors: Factor[], { model, interaction }: PlannerDraft) {
  const pairs = factors.flatMap(({ id }, index) =>
    factors.slice(index + 1).map((other) => [id, other.id].join(','))
  );
  const terms = factors.map(({ id }) => id);
  if (model !== 'main_effects') terms.push(...(interaction ? [interaction] : pairs));
  if (model === 'full_quadratic') terms.push(...factors.map(({ id }) => [id, id].join(',')));
  return { pairs, terms };
}

export function planningContrast(term: string) {
  const [first, second] = term.split(',');
  if (!second)
    return {
      label: 'low-to-high change',
      divisor: 2,
      definition: 'Use the absolute response difference between the high and low settings.',
    };
  if (first === second)
    return {
      label: 'curvature',
      divisor: 1,
      definition:
        'Use the absolute gap between the midpoint response and the mean of the two endpoint responses.',
    };
  return {
    label: 'difference of differences',
    divisor: 4,
    definition:
      'Find the first factor’s low-to-high response change at each endpoint of the second. Use the absolute difference between those changes.',
  };
}

function checkRange(row: PlannerDraft['factors'][number]): string | { allowsCenter: boolean } {
  const values = [row.low, row.high, row.step].map((value) => value.trim());
  if (values.some((value) => value.length > 41)) return 'Use at most 41 characters per setting.';
  const [low, high, step] = values.map(scaledConditionDecimal);
  if (low === null || high === null || (row.step.trim() && step === null))
    return 'Use decimals with at most 38 digits and 18 decimal places.';
  if (high <= low) return 'High must be greater than low.';
  const span = high - low;
  if (step !== null && (step <= 0 || span % step !== BigInt(0)))
    return 'The increment must be positive and divide the range exactly.';
  if (span % (BigInt(2) * (step ?? BigInt(1)))) return { allowsCenter: false };
  // A midpoint can need an extra digit. Only fractional trailing zeros can be dropped.
  const midpoint = ((high + low) / BigInt(2)).toString().replace('-', '');
  return { allowsCenter: midpoint.replace(/0{1,18}$/, '').length <= 38 };
}

export function runBudget(draft: PlannerDraft, width: number) {
  const quadratic = draft.model === 'full_quadratic';
  const maxRuns = Math.min(128, Number(draft.capacity ?? UNIT_CAPACITY) - Number(draft.reserve));
  const room = Math.min(maxRuns, Number(draft.count ?? 128));
  const centerAllowed = draft.factors.every((row) => {
    const check = checkRange(row);
    return typeof check === 'string' || check.allowsCenter;
  });
  const centers = draft.centers ?? (quadratic && centerAllowed && room >= 4 ? '2' : '0');
  // Multiples of four match standard sheets and leave room for estimating noise.
  const treatments = Math.max(quadratic ? 4 : 8, Math.ceil((width + (quadratic ? 1 : 2)) / 4) * 4);
  const count = draft.count ?? String(Math.max(2, Math.min(maxRuns, treatments + Number(centers))));
  const capacity =
    draft.capacity ?? String(Math.min(UNIT_CAPACITY, Number(count) + Number(draft.reserve)));
  return { count, centers, capacity };
}

export function plannerRequest(
  draft: PlannerDraft,
  factors: Factor[]
): DesignProposalRequest | string {
  const budget = runBudget(draft, plannerTerms(factors, draft).terms.length + 1);
  const count = Number(budget.count);
  const centers = Number(budget.centers);
  const capacity = Number(budget.capacity);
  const reserve = Number(draft.reserve);
  if (count + reserve > capacity)
    return 'Runs and the confirmation reserve must fit within total capacity.';
  if (count - centers < 2) return 'Include at least two non-center runs.';
  for (const [index, row] of draft.factors.entries()) {
    const check = checkRange(row);
    const name = factors[index].name;
    if (typeof check === 'string') return `${name} · ${check}`;
    if (centers && !check.allowsCenter)
      return `${name} needs an exact midpoint on the grid for center runs. Adjust the range or increment, or set center runs to zero.`;
  }
  const effect = Number(draft.change) / planningContrast(draft.term).divisor;
  const noise = Number(draft.noise);
  if (!(noise > 0 && noise <= 1e100 && effect > 0 && effect <= 1e100))
    return 'Use positive noise and response change values. Noise and the coded coefficient cannot exceed 10¹⁰⁰.';
  return {
    factors: draft.factors.map(({ factor_id, low, high, step }) => ({
      factor_id,
      low: low.trim(),
      high: high.trim(),
      step: nonblank(step),
    })),
    model: draft.model,
    interaction_factor_ids: draft.interaction ? draft.interaction.split(',') : [],
    term: draft.term.split(','),
    noise,
    effect,
    count,
    capacity,
    reserve,
    centers,
    seed: Number(draft.seed),
    placement: draft.placement,
  };
}
