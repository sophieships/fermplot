import type { DesignProposalRequest, SizingRequest } from '@/lib/api/endpoints/design-planner';
import type { AnalysisPlanRead } from '@/lib/api/endpoints/experiment-analysis-plan';
import type { Factor, PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import { scaledConditionDecimal } from '@/lib/validation/experiment-design.schema';
import type { PlanResponse } from './analysis-plan-display';
import { nonblank, UNIT_CAPACITY } from './design-utils';
import { termLabel } from './effects-display';

type Model = NonNullable<DesignProposalRequest['model']>;
export type PlannerDraft = {
  plannedCount: number;
  blocks: string[];
  hasUnlabeledBlock: boolean;
  block: string | null;
  newBlock: string;
  sizing: boolean;
  factors: { factor_id: string; low: string; high: string; step: string }[];
  category?: NonNullable<DesignProposalRequest['categorical']> & { pair: string[] };
  model: Model;
  interaction: string;
  term: string;
  response: PlanResponse | undefined;
  change: string;
  noise: string[];
  scale: SizingRequest['analysis_scale'] | '';
  goal: SizingRequest['goal']['kind'];
  target: string;
  halfWidth: string;
  margin: string;
  difference: string;
  pilot: boolean;
  pilotSd: string;
  pilotDf: string;
  confidence: string;
  count: string | null;
  centers: string | null;
  capacity: string | null;
  reserve: string;
  seed: string;
  placement: NonNullable<DesignProposalRequest['placement']>;
};

export function initialDraft(
  factors: Factor[],
  plan: AnalysisPlanRead,
  planned: PlannedUnit[]
): PlannerDraft {
  const plannedCount = planned.length;
  const category = factors.find(({ kind }) => kind === 'categorical');
  const levels = category?.active_version.levels;
  const axes = factors.filter(({ kind }) => kind === 'numeric');
  const model = plan.current?.document.effects_model ?? plan.effects_model_suggestion?.model;
  const supported =
    factors.length <= 6 &&
    (factors.length > 1 || model !== 'two_factor_interactions') &&
    !(levels && model === 'full_quadratic' && quadraticTooLarge(axes.length, levels.length));
  return {
    plannedCount,
    blocks: [
      '',
      ...new Set(planned.flatMap(({ block_label }) => (block_label ? [block_label] : []))),
    ].sort(),
    hasUnlabeledBlock: planned.some(({ block_label }) => !block_label),
    block: '',
    newBlock: '',
    sizing: false,
    category:
      category && levels ? { factor_id: category.id, levels, pair: levels.slice(0, 2) } : undefined,
    factors: axes.map(({ id }) => {
      const levels = plannedCount
        ? plan.equivalence_factors.find((option) => option.id === id)?.levels
        : undefined;
      return { factor_id: id, low: levels?.[0] ?? '', high: levels?.at(-1) ?? '', step: '' };
    }),
    model: (supported && model) || 'main_effects',
    interaction: '',
    term: factors[0].id,
    response: plannedCount ? undefined : plan.response_options.find((item) => !item.retired),
    noise: [''],
    change: '',
    scale: '',
    goal: 'detection',
    target: '80',
    halfWidth: '',
    margin: '',
    difference: '',
    pilot: false,
    pilotSd: '',
    pilotDf: '',
    confidence: '',
    count: null,
    centers: plannedCount ? '0' : null,
    capacity: plannedCount ? String(UNIT_CAPACITY) : null,
    reserve: '0',
    seed: '1',
    placement: 'random',
  };
}

export function plannerResponseLabel(
  response: Pick<PlanResponse, 'label' | 'unit_symbol' | 'scale'> | undefined,
  assumedScale?: PlannerDraft['scale'] | null
) {
  const scale = response?.scale ?? assumedScale;
  if (!scale) return 'Assumed response on the analysis scale';
  const unit = response?.unit_symbol ? ` (${response.unit_symbol})` : '';
  return `${response?.label ?? 'Assumed response'}${unit} · ${scale === 'log' ? 'natural log' : 'raw'} scale`;
}

export function plannerTermLabel(ids: string[], factors: Pick<Factor, 'id' | 'name'>[]) {
  return termLabel(ids.map((id) => factors.find((factor) => factor.id === id)!.name));
}

export function plannedChange(request: DesignProposalRequest) {
  if (request.effect === undefined) return `full contrast magnitude ${request.contrast_size}`;
  const contrast = planningContrast(request.term.join(','));
  return `${contrast.label} ${request.effect * contrast.divisor}`;
}

export function plannerTerms(factors: Factor[], { model, interaction }: PlannerDraft) {
  const pairs = factors.flatMap(({ id }, index) =>
    factors.slice(index + 1).map((other) => [id, other.id].join(','))
  );
  const terms = factors.map(({ id }) => id);
  if (model !== 'main_effects') terms.push(...(interaction ? [interaction] : pairs));
  if (model === 'full_quadratic')
    terms.push(
      ...factors.filter(({ kind }) => kind === 'numeric').map(({ id }) => [id, id].join(','))
    );
  return { pairs, terms };
}

export function planningContrast(term: string) {
  const [first, second] = term.split(',');
  if (!second)
    return {
      label: 'low-to-high change',
      divisor: 2,
      contrast: 'Response at high minus response at low.',
      definition: 'Use the absolute response difference between the high and low settings.',
    };
  if (first === second)
    return {
      label: 'curvature',
      divisor: 1,
      contrast: 'Average of the two endpoint responses minus the midpoint response.',
      definition:
        'Use the absolute gap between the midpoint response and the mean of the two endpoint responses.',
    };
  return {
    label: 'difference of differences',
    divisor: 4,
    contrast:
      'First factor’s high-minus-low difference when the second factor is high, minus that difference when the second factor is low.',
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

function crossedComposite(axes: number, labels: number) {
  return (2 ** axes + 2 * axes) * labels;
}

export function quadraticTooLarge(axes: number, labels: number) {
  return crossedComposite(axes, labels) > 128;
}

export function runBudget(draft: PlannerDraft, width: number) {
  if (draft.sizing) return { capacity: draft.capacity ?? '' };
  const quadratic = draft.model === 'full_quadratic';
  const maxRuns = Math.min(
    128,
    Number(draft.capacity ?? UNIT_CAPACITY) - draft.plannedCount - Number(draft.reserve)
  );
  const room = Math.min(maxRuns, Number(draft.count ?? 128));
  const centerAllowed = draft.factors.every((row) => {
    const check = checkRange(row);
    return typeof check === 'string' || check.allowsCenter;
  });
  const centers = draft.centers ?? (quadratic && centerAllowed && room >= 4 ? '2' : '0');
  const axes = draft.factors.length;
  const labels = draft.category?.levels.length;
  // Start with room for two copies on one axis or the full composite crossing when it fits.
  const treatments = labels
    ? quadratic || crossedComposite(axes, labels) <= maxRuns - Number(centers)
      ? crossedComposite(axes, labels)
      : 2 ** axes * labels
    : Math.max(quadratic ? 4 : 8, Math.ceil((width + (quadratic ? 1 : 2)) / 4) * 4);
  const count =
    draft.count ??
    String(Math.max(draft.plannedCount ? 1 : 2, Math.min(maxRuns, treatments + Number(centers))));
  const capacity =
    draft.capacity ?? String(Math.min(UNIT_CAPACITY, Number(count) + Number(draft.reserve)));
  return { count, centers, capacity };
}

function sizingInputs(draft: PlannerDraft) {
  const analysis_scale = draft.response?.scale ?? draft.scale;
  if (!analysis_scale) return 'Choose an analysis scale.';
  const target = Number(draft.target) / 100;
  if (!(target > 0 && target < 1)) return 'Enter a target strictly between 0% and 100%.';
  const goal: SizingRequest['goal'] =
    draft.goal === 'detection'
      ? { kind: draft.goal, change: Number(draft.change) }
      : draft.goal === 'precision'
        ? { kind: draft.goal, half_width: Number(draft.halfWidth) }
        : {
            kind: draft.goal,
            margin: Number(draft.margin),
            true_difference: Number(draft.difference),
          };
  if (
    goal.kind === 'equivalence' &&
    !(draft.difference && Math.abs(goal.true_difference) < goal.margin)
  )
    return 'Enter a signed true difference strictly inside the equivalence limits.';
  const noise = draft.noise.filter(Boolean).map(Number);
  if (!noise.length && !draft.pilot) return 'Enter a residual SD or include a pilot.';
  const pilot: SizingRequest['pilot'] = draft.pilot
    ? {
        assumption: 'independent_transferable_gaussian',
        sd: Number(draft.pilotSd),
        df: Number(draft.pilotDf),
        confidence: Number(draft.confidence) / 100,
      }
    : null;
  if (pilot && !(pilot.confidence > 0.5 && pilot.confidence < 1))
    return 'Enter one-sided confidence strictly between 50% and 100%.';
  return { analysis_scale, response_id: draft.response?.id, target, goal, noise, pilot };
}

export function plannerRequest(
  draft: PlannerDraft,
  factors: Factor[]
): DesignProposalRequest | SizingRequest | string {
  const budget = runBudget(draft, plannerTerms(factors, draft).terms.length + 1);
  const capacity = Number(budget.capacity);
  const reserve = Number(draft.reserve);
  const count = Number(budget.count ?? 0);
  const centers = Number(budget.centers ?? 0);
  if (draft.sizing) {
    if (reserve >= capacity) return 'Leave at least one run after the confirmation reserve.';
  } else if (draft.plannedCount) {
    if (draft.plannedCount + count + reserve > capacity)
      return 'Existing units, additions and the confirmation reserve must fit within total capacity.';
    if (centers > count) return 'Center runs cannot exceed the number of additions.';
    if (draft.block === null && draft.blocks.includes(draft.newBlock.trim()))
      return 'Use a distinct label for the new block or choose an existing block.';
  } else {
    if (count + reserve > capacity)
      return 'Runs and the confirmation reserve must fit within total capacity.';
    if (count - centers < 2) return 'Include at least two non-center runs.';
  }
  const { category } = draft;
  const mixedQuadratic = category && draft.model === 'full_quadratic';
  for (const [index, row] of draft.factors.entries()) {
    const check = checkRange(row);
    const name = factors[index].name;
    if (typeof check === 'string') return `${name} · ${check}`;
    if (mixedQuadratic && !check.allowsCenter)
      return `${name} needs an exact midpoint on the grid for a mixed quadratic. Adjust the range or increment.`;
    if (centers && !check.allowsCenter)
      return `${name} needs an exact midpoint on the grid for center runs. Adjust the range or increment, or set center runs to zero.`;
  }
  if (mixedQuadratic && draft.factors.length === 1 && !centers)
    return 'Include at least one numeric center to estimate curvature on one axis.';
  const design = {
    factors: draft.factors.map(({ factor_id, low, high, step }) => ({
      factor_id,
      low: low.trim(),
      high: high.trim(),
      step: nonblank(step),
    })),
    model: draft.model,
    interaction_factor_ids: draft.interaction ? draft.interaction.split(',') : [],
    term: draft.term.split(','),
    capacity,
    reserve,
    seed: Number(draft.seed),
    placement: draft.placement,
  };
  if (draft.sizing) {
    const sizing = sizingInputs(draft);
    return typeof sizing === 'string' ? sizing : { ...design, ...sizing };
  }
  const noise = Number(draft.noise[0]);
  const response = draft.response
    ? { response_id: draft.response.id }
    : draft.scale
      ? { analysis_scale: draft.scale }
      : {};
  if (category) {
    if (!draft.response && !draft.scale) return 'Choose an analysis scale.';
    const contrast_size = Number(draft.change);
    if (![noise, contrast_size].every((value) => value >= 1e-100 && value <= 1e100))
      return 'Use a residual SD and full contrast magnitude from 10⁻¹⁰⁰ to 10¹⁰⁰.';
    const { factor_id, levels, pair } = category;
    return {
      ...design,
      ...response,
      categorical: design.term.includes(factor_id)
        ? { factor_id, levels, pair }
        : { factor_id, levels },
      contrast_size,
      noise,
      count,
      centers,
    };
  }
  const effect = Number(draft.change) / planningContrast(draft.term).divisor;
  if (!(noise > 0 && noise <= 1e100 && effect > 0 && effect <= 1e100))
    return 'Use positive noise and response change values. Noise and the coded coefficient cannot exceed 10¹⁰⁰.';
  const followUp = draft.plannedCount
    ? {
        response_id: draft.response?.id ?? null,
        block_label: nonblank(draft.block ?? draft.newBlock),
      }
    : response;
  return { ...design, ...followUp, noise, effect, count, centers };
}
