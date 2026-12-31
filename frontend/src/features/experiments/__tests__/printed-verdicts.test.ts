import { expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { comparisonFormatter } from '@/lib/format-measurement';
import { limitText } from '../components/results-effects-candidate';
import { verdict as equivalenceVerdict } from '../components/results-effects-equivalence';
import { formatPValue } from '../lib/effects-display';
import {
  confirmationComparisons,
  decisionNote,
  effectComparisons,
  effectDecisions,
  equivalenceComparisons,
  predictionComparisons,
} from '../lib/printed-comparisons';
import {
  confirmation,
  type EquivalenceCase,
  equivalence,
  limitedCandidate,
} from './printed-verdict-fixtures';

it.each<
  [string, [number | null, number | null], number, [number, number], [string, string, string]]
>([
  [
    'an ordinary pass',
    [null, 40],
    38.4123,
    [36.8123, 39.7123],
    ['38.41', '36.81 to 39.71', '< 40'],
  ],
  ['a bound on the limit', [null, 40], 38.4, [36.8, 40], ['38.4', '36.8 to 40', '< 40']],
  [
    'an estimate rounding onto the limit',
    [null, 40],
    39.998,
    [39.1, 40.9],
    ['39.998', '39.1 to 40.9', '< 40'],
  ],
  [
    'a small limit',
    [null, 1e-7],
    9e-8,
    [8e-8, 1.00004e-7],
    ['9.0e-8', '8.0e-8 to 1.00004e-7', '< 1e-7'],
  ],
  [
    'a large limit',
    [null, 1234567],
    1200000,
    [1165000, 1234566.5],
    ['1.2e6', '1.165e6 to 1.2345665e6', '< 1234567'],
  ],
])(
  'prints a proposed setting beside its limit: %s',
  (_, [lower, upper], estimate, bounds, texts) => {
    const candidate = limitedCandidate(
      { estimate, confidence: bounds, prediction: bounds, one_sided: bounds },
      { lower, upper, verdict: 'unknown' }
    );
    const [limit] = candidate.limits;
    const format = comparisonFormatter(
      predictionComparisons({ prediction: limit.prediction, limit })
    );
    expect([
      format(estimate),
      bounds.map((bound) => format(bound)).join(' to '),
      limitText(limit),
    ]).toEqual(texts);
  }
);

it.each([
  ['passes on', 271.5, '271.5', 271.5],
  ['passes above', 272.04, '272', 271.5],
  ['passes on', 270.1234567890123, '270.1234567890123', 270.1234567890123],
  ['fails one step below', 0.3, '0.3', 0.1 + 0.2],
])('prints a new run that %s an inclusive limit (%s)', (_, value, text, lower) => {
  const limit = { lower, upper: null, verdict: 'unknown' as const };
  const group = confirmation(value, [0.1, 278], true, limit);
  expect(comparisonFormatter(confirmationComparisons(group))(value)).toBe(text);
  expect(limitText(limit, 'g/L', true)).toBe(`≥ ${lower} g/L`);
});

it.each<EquivalenceCase>([
  [
    'inside a ratio margin',
    'log',
    [0.8, 1.25],
    [1.02, 0.80003, 1.24998, 0.0441],
    'equivalent',
    ['1.02', '0.80003', '1.24998', '0.0441', 'Equivalent'],
  ],
  [
    'around an estimate just inside its margin',
    'raw',
    [-0.49998, 0.49998],
    [0.49996, 0.31996, 0.67996, 0.4999],
    'not_shown_equivalent',
    ['0.49996', '0.32', '0.68', '0.4999', 'Not shown equivalent'],
  ],
  [
    'around an estimate just clear of no change',
    'log',
    [0.8, 1.25],
    [1.00003, 0.97, 1.031, 0.0021],
    'equivalent',
    ['1.00003', '0.97', '1.031', '0.0021', 'Equivalent'],
  ],
  [
    'just clear of no change within a ratio margin',
    'log',
    [0.8, 1.25],
    [1.02, 1.00002, 1.0404, 0.0021],
    'equivalent',
    ['1.02', '1.00002', '1.04', '0.0021', 'Equivalent'],
  ],
  [
    'on the margin at zero residual error',
    'raw',
    [-1.2344, 1.2344],
    [1.2343999999999997, 1.2343999999999997, 1.2343999999999997, 0.5],
    'not_shown_equivalent',
    [
      '1.2343999999999997',
      '1.2343999999999997',
      '1.2343999999999997',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'on a ratio margin at zero residual error',
    'log',
    [0.8, 1.25],
    [1.2499999999999998, 1.2499999999999998, 1.2499999999999998, 0.5],
    'not_shown_equivalent',
    [
      '1.2499999999999998',
      '1.2499999999999998',
      '1.2499999999999998',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'touching the reported margin despite a p-value below the test level',
    'raw',
    [-0.5, 0.5],
    [0.4, 0.3, 0.5, 0.04999999999999999],
    'not_shown_equivalent',
    [
      '0.4',
      '0.3',
      '0.5',
      '0.04999999999999999',
      'Not shown equivalent · The TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'touching the lower margin despite a p-value below the test level',
    'raw',
    [-0.5, 0.5],
    [-0.4, -0.5, -0.3, 0.04999999999999999],
    'not_shown_equivalent',
    [
      '-0.4',
      '-0.5',
      '-0.3',
      '0.04999999999999999',
      'Not shown equivalent · The TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'centered on a margin with residual error',
    'raw',
    [-0.5, 0.5],
    [0.5, 0.31, 0.69, 0.5],
    'not_shown_equivalent',
    ['0.5', '0.31', '0.69', '0.5000', 'Not shown equivalent'],
  ],
  [
    'outside the margin at zero residual error',
    'raw',
    [-0.5, 0.5],
    [0.7, 0.7, 0.7, 1],
    'not_shown_equivalent',
    ['0.7', '0.7', '0.7', '1.0000', 'Not shown equivalent'],
  ],
  [
    'on the margin of large recorded values',
    'raw',
    [-0.1, 0.1],
    [0.09999999997671694, 0.09999999997671694, 0.09999999997671694, 0.5],
    'not_shown_equivalent',
    [
      '0.09999999997671694',
      '0.09999999997671694',
      '0.09999999997671694',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'whose log leaves a ratio margin at a p-value below the test level',
    'log',
    [0.12, 3],
    [0.14, 0.12000000000000001, 0.1633, 0.04999999999999999],
    'not_shown_equivalent',
    [
      '0.14',
      '0.12000000000000001',
      '0.1633',
      '0.04999999999999999',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'whose log leaves a ratio margin at an end its ratios cannot name',
    'log',
    [0.12, 1.01],
    [0.348, 0.12000000000000001, 1.0099999999999998, 0.05],
    'not_shown_equivalent',
    [
      '0.348',
      '0.12000000000000001',
      '1.0099999999999998',
      '0.0500',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'one step inside a ratio margin',
    'log',
    [0.5, 2.76],
    [2.4, 2.087, 2.7599999999999993, 0.04999999999999999],
    'equivalent',
    ['2.4', '2.087', '2.759999999999999', '0.04999999999999999', 'Equivalent'],
  ],
  [
    'one step inside a raw margin at the test level',
    'raw',
    [-0.5, 0.5],
    [0.4, 0.3, 0.49999999999999994, 0.05],
    'equivalent',
    [
      '0.4',
      '0.3',
      '0.4999999999999999',
      '0.0500',
      'Equivalent · The TOST interval is strictly inside the margin.',
    ],
  ],
  [
    'on a margin in exponent notation',
    'raw',
    [-9.94e-7, 9.94e-7],
    [9.939999999999997e-7, 9.939999999999995e-7, 9.94e-7, 0.04773298313335456],
    'not_shown_equivalent',
    [
      '9.939999999999997e-7',
      '9.939999999999995e-7',
      '9.94e-7',
      '0.0477',
      'Not shown equivalent · The TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'one step inside a ratio margin at zero residual error',
    'log',
    [0.8, 1.25],
    [1.2499999999999998, 1.2499999999999998, 1.2499999999999998, 0],
    'equivalent',
    ['1.2499999999999998', '1.2499999999999998', '1.2499999999999998', '< 0.0001', 'Equivalent'],
  ],
])('prints an equivalence interval %s as its verdict reads it', (...row) => {
  const [, , , [estimate, low, high, p], , texts] = row;
  const entry = equivalence(row, effectsPayload.responses[0].response_id);
  const format = comparisonFormatter(equivalenceComparisons(entry));
  expect([
    ...[estimate, low, high].map((value) => format(value)),
    formatPValue(p, 0.05),
    equivalenceVerdict(entry, 0.05),
  ]).toEqual(texts);
});

type Effect = EffectsFit['effects'][number];

function temperatureEffect(scale: EffectsFit['scale']): Effect {
  const { effects } = effectsPayload.responses[scale === 'log' ? 1 : 0].fit!;
  return effects.find((item) => item.factor === 'Temperature')!;
}

it.each<
  [
    string,
    EffectsFit['scale'],
    [estimate: number, low: number, high: number, threshold: number | null],
    boolean,
    Effect['best_call'],
    [estimate: string, low: string, high: string, threshold: string],
    boolean,
  ]
>([
  [
    'an interval just clear of no change',
    'log',
    [1.0498, 1.00031, 1.1018, 1.04962],
    true,
    null,
    ['1.0498', '1.0003', '1.102', '1.0496'],
    false,
  ],
  [
    'a ratio below one',
    'log',
    [0.95256, 0.90762, 0.99973, 1.04951],
    true,
    null,
    ['0.95256', '0.9076', '0.9997', '1.0495'],
    false,
  ],
  [
    'a ratio whose reciprocal only just clears its threshold',
    'log',
    [0.66666666666655, 0.5, 0.9, 1.5],
    true,
    null,
    ['0.6666666666665', '0.5', '0.9', '1.5'],
    false,
  ],
  [
    'a detected ratio whose rounded reciprocal equals its threshold',
    'log',
    [0.7999999999999999, 0.65, 0.98, 1.25],
    true,
    null,
    ['0.7999999999999999', '0.65', '0.98', '1.25'],
    false,
  ],
  [
    'an undetected ratio whose rounded reciprocal equals its threshold',
    'log',
    [1.2499999999999998, 0.98, 1.6, 1.25],
    false,
    null,
    ['1.2499999999999998', '0.98', '1.6', '1.25'],
    false,
  ],
  [
    'an interval that covers no change',
    'log',
    [1.0492, 0.99996, 1.1009, 1.04924],
    false,
    null,
    ['1.0492', '0.99996', '1.101', '1.04924'],
    false,
  ],
  [
    'a decrease exactly on its threshold',
    'log',
    [0.8187307530779818, 0.6703200460356393, 1, 1.2214027581601699],
    false,
    null,
    ['0.8187308', '0.6703', '1', '1.221403'],
    false,
  ],
  [
    'an increase exactly on its threshold',
    'log',
    [1.2214027581601699, 1, 1.4918246976412703, 1.2214027581601699],
    false,
    null,
    ['1.221', '1', '1.492', '1.221'],
    false,
  ],
  [
    'a decrease clear of its threshold',
    'log',
    [0.7788007830714049, 0.6376281516217733, 0.951229424500714, 1.2214027581601699],
    true,
    null,
    ['0.7788', '0.6376', '0.9512', '1.221'],
    false,
  ],
  [
    'an increase that rounds onto its threshold',
    'log',
    [1.2214027581601699, 1.0000000000000002, 1.4918246976412703, 1.2214027581601699],
    true,
    null,
    ['1.221', '1.0000000000000002', '1.492', '1.221'],
    true,
  ],
  ['a change too small for its ratio', 'log', [1, 1, 1, 1], true, null, ['1', '1', '1', '1'], true],
  [
    'a difference that rounds onto its threshold',
    'raw',
    [0.2, 1e-18, 0.4, 0.2],
    true,
    null,
    ['0.2', '1.0e-18', '0.4', '0.2'],
    true,
  ],
  [
    'a level whose interval ends on no change',
    'log',
    [1.2, 1, 1.4, null],
    true,
    'best',
    ['1.2', '1', '1.4', '--'],
    false,
  ],
])(
  'prints %s as its detection reads it',
  (_, scale, numbers, resolved, best_call, texts, noted) => {
    const [estimate, low, high, resolution_threshold] = numbers;
    const effect = {
      ...temperatureEffect(scale),
      estimate,
      low,
      high,
      resolution_threshold,
      resolved,
      best_call,
    };
    const format = comparisonFormatter(effectComparisons(effect, scale));
    expect(numbers.map((value) => format(value))).toEqual(texts);
    expect(decisionNote(format, effectDecisions(effect, scale))).toBe(
      noted ? ' · Decided before rounding' : ''
    );
  }
);

it('prints decreases on their thresholds as not beyond them', () => {
  for (let index = 1; index <= 40; index += 1) {
    const width = 0.05 * index;
    const effect = {
      ...temperatureEffect('log'),
      estimate: Math.exp(-width),
      low: Math.exp(-2 * width),
      high: 1,
      resolution_threshold: Math.exp(width),
      detectable_effect: Math.exp(1.4 * width),
      resolved: false,
    };
    const format = comparisonFormatter(effectComparisons(effect, 'log'));
    const texts = [effect.estimate, effect.resolution_threshold].map((value) => format(value));
    const [estimate, threshold] = texts.map((text) => {
      const [whole, fraction = ''] = text.split('.');
      return { digits: BigInt(whole + fraction), places: fraction.length };
    });
    const one = BigInt(10) ** BigInt(estimate.places + threshold.places);
    expect(decisionNote(format, effectDecisions(effect, 'log'))).toBe('');
    expect(estimate.digits * threshold.digits >= one, texts.join(' × ')).toBe(true);
  }
});

it.each([
  [0.0312, '0.0312'],
  [0.0499999999996, '0.0499999999996'],
  [0.049999999999999996, '0.049999999999999996'],
  [0.05, '0.0500'],
  [0.05004, '0.05004'],
  [0.00002, '< 0.0001'],
])('prints a p of %s on its side of the test level', (p, text) => {
  expect(formatPValue(p, 0.05)).toBe(text);
});
