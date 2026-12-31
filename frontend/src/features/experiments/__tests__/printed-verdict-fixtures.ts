import type { EffectsFit } from '@/lib/api/endpoints/study-results';

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];
type Equivalence = EffectsFit['equivalence'][number];

const setting = {
  coded: { Temperature: '30', IPTG: '0.1' },
  natural: { Temperature: '30', IPTG: '0.1' },
};
const support = { status: 'tested' as const, leverage: 0.4, max_leverage: 0.6 };

export function limitedCandidate(
  intervals: Pick<Candidate['prediction'], 'estimate' | 'confidence' | 'prediction'> & {
    one_sided: [number, number];
  },
  limit: Pick<Candidate['limits'][number], 'lower' | 'upper' | 'verdict'>
): Candidate {
  const prediction = { ...intervals, support, runs: 1 as const, block: null };
  const wide: [number, number] = [4, 6];
  return {
    ...setting,
    prediction: { ...prediction, estimate: 5, confidence: wide, prediction: wide, one_sided: wide },
    limits: [
      {
        response_id: '381737ce-0f38-4152-9bd9-7ce83fd316d7',
        label: 'Acetate',
        unit: 'g/L',
        ...limit,
        bounds: intervals.one_sided,
        prediction,
        reason: null,
      },
    ],
    on_leverage_boundary: false,
    on_box_face: false,
  };
}

export function confirmation(
  value: number,
  interval: [number, number],
  inside: boolean,
  limit: Confirmation['runs'][number]['limits'][number]
): Confirmation {
  return {
    ...setting,
    block: null,
    prediction: { estimate: (interval[0] + interval[1]) / 2, support, interval },
    m: 1,
    units: 1,
    grouped_units: false,
    mean: value,
    inside,
    runs: [
      {
        run_id: '00000000-0000-4000-8000-000000000011',
        run_name: 'New run',
        value,
        limits: [limit],
      },
    ],
    reason: null,
  };
}

export type EquivalenceCase = [
  name: string,
  scale: EffectsFit['scale'],
  margin: [low: number, high: number],
  numbers: [estimate: number, low: number, high: number, p: number],
  verdict: NonNullable<Equivalence['result']>['verdict'],
  texts: [estimate: string, low: string, high: string, p: string, verdict: string],
];

export function equivalence(
  [, scale, margin, [estimate, low, high, p_value], verdict]: EquivalenceCase,
  response_id: string
): Equivalence {
  const target = {
    response_id,
    factor_id: '00000000-0000-4000-8000-000000000001',
    level: '37',
    reference_level: '30',
  };
  return {
    target:
      scale === 'log'
        ? { ...target, ratio_low: margin[0], ratio_high: margin[1] }
        : { ...target, low: margin[0], high: margin[1] },
    factor: 'Temperature',
    after_results: false,
    result: { interval_level: 0.9, estimate, low, high, p_value, verdict },
  };
}
