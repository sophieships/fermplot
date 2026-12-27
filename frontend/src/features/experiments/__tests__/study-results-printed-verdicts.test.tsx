import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Verdict = Candidate['limits'][number]['verdict'];
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];

async function renderFit(change: (fit: EffectsFit) => void, scale: 'raw' | 'log' = 'raw') {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[scale === 'log' ? 1 : 0];
  const fit = response.fit!;
  change(fit);
  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  if (scale === 'log') await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  return within(screen.getByRole('region', { name: `Effects of ${response.label}` }));
}

const setting = {
  coded: { Temperature: '30', IPTG: '0.1' },
  natural: { Temperature: '30', IPTG: '0.1' },
};

it.each<
  [
    string,
    [number | null, number | null],
    Verdict,
    number,
    [number, number],
    [string, string, string],
  ]
>([
  [
    'an ordinary pass',
    [null, 40],
    'pass',
    38.4123,
    [36.8123, 39.7123],
    ['38.41', '36.81 to 39.71', '< 40'],
  ],
  [
    'a pass just under the limit',
    [null, 40],
    'pass',
    38.4,
    [36.8, 39.9996],
    ['38.4', '36.8 to 39.9996', '< 40'],
  ],
  ['a bound on the limit', [null, 40], 'unknown', 38.4, [36.8, 40], ['38.4', '36.8 to 40', '< 40']],
  [
    'a limit of five figures',
    [23.781, null],
    'unknown',
    24.4,
    [23.7805, 25],
    ['24.4', '23.78 to 25', '> 23.781'],
  ],
  [
    'an estimate rounding onto the limit',
    [null, 40],
    'unknown',
    39.998,
    [39.1, 40.9],
    ['39.998', '39.1 to 40.9', '< 40'],
  ],
  [
    'a negative range',
    [-0.12154, 0.1216],
    'unknown',
    -0.05,
    [-0.121544, 0.03],
    ['-0.05', '-0.121544 to 0.03', '-0.12154 to 0.1216'],
  ],
  [
    'a small limit',
    [null, 1e-7],
    'unknown',
    9e-8,
    [8e-8, 1.00004e-7],
    ['9.0e-8', '8.0e-8 to 1.00004e-7', '< 1e-7'],
  ],
  [
    'a large limit',
    [null, 1234567],
    'pass',
    1200000,
    [1165000, 1234566.5],
    ['1.2e6', '1.165e6 to 1.2345665e6', '< 1234567'],
  ],
])(
  'prints a proposed setting beside its limit: %s',
  async (_, [lower, upper], verdict, estimate, bounds, [estimateText, boundsText, limitText]) => {
    const prediction: Candidate['prediction'] = {
      estimate,
      confidence: bounds,
      prediction: bounds,
      one_sided: bounds,
      support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
      runs: 1,
      block: null,
    };
    const panel = await renderFit((fit) => {
      fit.candidates = [
        {
          ...setting,
          prediction,
          limits: [
            {
              response_id: '381737ce-0f38-4152-9bd9-7ce83fd316d7',
              label: 'Acetate',
              unit: 'g/L',
              lower,
              upper,
              verdict,
              bounds,
              prediction,
              reason: null,
            },
          ],
          on_leverage_boundary: false,
          on_box_face: false,
        },
      ];
    });
    const row = within(panel.getByRole('row', { name: /^Acetate/ }));
    const [forecast, limit, judged] = row.getAllByRole('cell');
    expect(within(forecast).getByText(`${estimateText} g/L`)).toBeVisible();
    expect(within(forecast).getByText(`${boundsText} g/L`)).toBeVisible();
    expect(limit).toHaveTextContent(new RegExp(`^${limitText} g/L$`));
    expect(judged).toHaveTextContent(`${verdict}${boundsText} g/L`);
  }
);

it('prints an estimate inside every bound the candidate table shows for it', async () => {
  const prediction: Candidate['prediction'] = {
    estimate: 10.0004,
    confidence: [10.0002, 10.0006],
    prediction: [10.0001, 10.0007],
    one_sided: [10.00016, 10.00064],
    support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
    runs: 1,
    block: null,
  };
  const panel = await renderFit((fit) => {
    fit.candidates = [
      {
        ...setting,
        prediction,
        limits: [
          {
            response_id: '381737ce-0f38-4152-9bd9-7ce83fd316d7',
            label: 'Acetate',
            unit: 'g/L',
            lower: null,
            upper: 11,
            verdict: 'pass',
            bounds: [10.00016, 10.00064],
            prediction,
            reason: null,
          },
        ],
        on_leverage_boundary: false,
        on_box_face: false,
      },
    ];
  });
  const [forecast, , judged] = within(panel.getByRole('row', { name: /^Acetate/ })).getAllByRole(
    'cell'
  );
  expect(within(forecast).getByText('10.0004 g/L')).toBeVisible();
  expect(within(forecast).getByText('10.00016 to 10.00064 g/L')).toBeVisible();
  expect(judged).toHaveTextContent('pass10.00016 to 10.00064 g/L');
});

function confirmation(
  value: number,
  interval: [number, number],
  inside: boolean,
  limit: Confirmation['runs'][number]['limits'][number]
): Confirmation {
  return {
    ...setting,
    block: null,
    prediction: {
      estimate: (interval[0] + interval[1]) / 2,
      support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
      interval,
    },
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

it.each([
  ['fails just below', 271.46, 'fail', '271.46'],
  ['passes on', 271.5, 'pass', '271.5'],
  ['passes above', 272.04, 'pass', '272'],
  ['passes on', 270.1234567890123, 'pass', '270.1234567890123', 270.1234567890123],
  ['fails one step below', 0.3, 'fail', '0.3', 0.1 + 0.2],
] as const)(
  'prints a new run that %s an inclusive limit (%s)',
  async (_, value, verdict, text, lower = 271.5) => {
    const limit = { lower, upper: null, verdict };
    const panel = await renderFit((fit) => {
      fit.confirmations = [confirmation(value, [0.1, 278], true, limit)];
    });
    expect(panel.getByRole('columnheader', { name: `Limit ≥ ${lower} g/L` })).toBeVisible();
    expect(panel.getByRole('row', { name: `New run ${text} g/L ${verdict}` })).toBeVisible();
  }
);

it('prints a mean outside its prediction interval outside it', async () => {
  const limit = { lower: 5, upper: null, verdict: 'pass' as const };
  const panel = await renderFit((fit) => {
    fit.confirmations = [confirmation(12.2633, [6.407, 12.2567], false, limit)];
  });
  const section = within(panel.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getByText('Outside')).toBeVisible();
  expect(section.getAllByText('12.263 g/L')).toHaveLength(2);
  expect(section.getByText('6.407 to 12.257 g/L')).toBeVisible();
});

it('prints a grouped mean between the runs it averages', async () => {
  const limit = { lower: 5, upper: null, verdict: 'pass' as const };
  const group = confirmation(10.002, [10.0019, 11.0021], true, limit);
  const [first] = group.runs;
  const panel = await renderFit((fit) => {
    fit.confirmations = [
      {
        ...group,
        m: 2,
        runs: [
          { ...first, run_name: 'Low run', value: 10.001 },
          {
            ...first,
            run_id: '00000000-0000-4000-8000-000000000012',
            run_name: 'High run',
            value: 10.003,
          },
        ],
      },
    ];
  });
  const section = within(panel.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getByText('Arithmetic mean').nextSibling).toHaveTextContent(/^10\.002 g\/L$/);
  expect(section.getByText('10.0019 to 11.0021 g/L')).toBeVisible();
  expect(section.getByRole('row', { name: 'Low run 10.001 g/L pass' })).toBeVisible();
  expect(section.getByRole('row', { name: 'High run 10.003 g/L pass' })).toBeVisible();
});

it('prints a forecast on its side of the limit when censoring leaves no interval', async () => {
  const limit = { lower: null, upper: 40, verdict: 'pass' as const };
  const group = confirmation(38, [1, 2], true, limit);
  const panel = await renderFit((fit) => {
    fit.confirmations = [
      {
        ...group,
        prediction: { ...group.prediction!, estimate: 39.9996, interval: null },
        mean: null,
        inside: null,
      },
    ];
  });
  expect(panel.getByRole('columnheader', { name: 'Limit ≤ 40 g/L' })).toBeVisible();
  expect(panel.getByText('Predicted').nextSibling).toHaveTextContent(/^39\.9996 g\/L$/);
});

it.each([
  [1, 'Outside tested ranges or combinations: Temperature'],
  [
    2,
    'Representative setting shown · At least one grouped setting is outside tested ranges or combinations: Temperature',
  ],
])('says which setting of %i held-out runs is outside the tested range', async (count, text) => {
  const limit = { lower: 5, upper: null, verdict: 'pass' as const };
  const group = confirmation(8, [7, 9], true, limit);
  const panel = await renderFit((fit) => {
    fit.confirmations = [
      {
        ...group,
        prediction: {
          ...group.prediction!,
          support: {
            status: 'outside_range',
            leverage: 0.4,
            max_leverage: 0.6,
            factors: ['Temperature'],
          },
        },
        m: count,
        runs: Array.from({ length: count }, (_, index) => ({
          ...group.runs[0],
          run_id: `00000000-0000-4000-8000-00000000001${index}`,
        })),
      },
    ];
  });
  expect(panel.getByText(text)).toBeVisible();
});

it('prints a cell mean inside its interval', async () => {
  const panel = await renderFit((fit) => {
    fit.cells[0] = { ...fit.cells[0], estimate: 10.0002, low: 10.0001, high: 10.0003 };
  });
  const table = within(panel.getByRole('region', { name: 'Cell means for Titer' }));
  expect(
    table.getByRole('row', { name: '30 0.1 10.0002 g/L 10.0001 g/L to 10.0003 g/L 4' })
  ).toBeVisible();
});

type Equivalence = EffectsFit['equivalence'][number];

it.each<
  [
    string,
    'raw' | 'log',
    [number, number],
    Omit<NonNullable<Equivalence['result']>, 'interval_level'>,
    string[],
  ]
>([
  [
    'inside a raw margin',
    'raw',
    [-1.5, 1.5],
    { estimate: 0.5333, low: -0.4332, high: 1.49993, p_value: 0.04996, verdict: 'equivalent' },
    ['0.5333 g/L', '-0.4332 to 1.4999 g/L', '0.04996', 'Equivalent'],
  ],
  [
    'across a negative end printed in full',
    'raw',
    [-0.12154, 0.1216],
    {
      estimate: -0.0758,
      low: -0.121544,
      high: -0.03006,
      p_value: 0.05002,
      verdict: 'not_shown_equivalent',
    },
    ['-0.0758 g/L', '-0.121544 to -0.03006 g/L', '0.05002', 'Not shown equivalent'],
  ],
  [
    'inside a ratio margin',
    'log',
    [0.8, 1.25],
    { estimate: 1.02, low: 0.80003, high: 1.24998, p_value: 0.0441, verdict: 'equivalent' },
    ['1.02 ×', '0.80003 to 1.24998 ×', '0.0441', 'Equivalent'],
  ],
  [
    'around an estimate just inside its margin',
    'raw',
    [-0.49998, 0.49998],
    {
      estimate: 0.49996,
      low: 0.31996,
      high: 0.67996,
      p_value: 0.4999,
      verdict: 'not_shown_equivalent',
    },
    ['0.49996 g/L', '0.32 to 0.68 g/L', '0.4999', 'Not shown equivalent'],
  ],
  [
    'around an estimate just clear of no change',
    'log',
    [0.8, 1.25],
    { estimate: 1.00003, low: 0.97, high: 1.031, p_value: 0.0021, verdict: 'equivalent' },
    ['1.00003 ×', '0.97 to 1.031 ×', '0.0021', 'Equivalent'],
  ],
  [
    'just clear of no change within a ratio margin',
    'log',
    [0.8, 1.25],
    { estimate: 1.02, low: 1.00002, high: 1.0404, p_value: 0.0021, verdict: 'equivalent' },
    ['1.02 ×', '1.00002 to 1.04 ×', '0.0021', 'Equivalent'],
  ],
  [
    'on the margin at zero residual error',
    'raw',
    [-1.2344, 1.2344],
    {
      estimate: 1.2343999999999997,
      low: 1.2343999999999997,
      high: 1.2343999999999997,
      p_value: 0.5,
      verdict: 'not_shown_equivalent',
    },
    [
      '1.2343999999999997 g/L',
      '1.2343999999999997 to 1.2343999999999997 g/L',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'on a ratio margin at zero residual error',
    'log',
    [0.8, 1.25],
    {
      estimate: 1.2499999999999998,
      low: 1.2499999999999998,
      high: 1.2499999999999998,
      p_value: 0.5,
      verdict: 'not_shown_equivalent',
    },
    [
      '1.2499999999999998 ×',
      '1.2499999999999998 to 1.2499999999999998 ×',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'touching the reported margin despite a p-value below the test level',
    'raw',
    [-0.5, 0.5],
    {
      estimate: 0.4,
      low: 0.3,
      high: 0.5,
      p_value: 0.04999999999999999,
      verdict: 'not_shown_equivalent',
    },
    [
      '0.4 g/L',
      '0.3 to 0.5 g/L',
      '0.04999999999999999',
      'Not shown equivalent · The TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'centered on a margin with residual error',
    'raw',
    [-0.5, 0.5],
    { estimate: 0.5, low: 0.31, high: 0.69, p_value: 0.5, verdict: 'not_shown_equivalent' },
    ['0.5 g/L', '0.31 to 0.69 g/L', '0.5000', 'Not shown equivalent'],
  ],
  [
    'outside the margin at zero residual error',
    'raw',
    [-0.5, 0.5],
    { estimate: 0.7, low: 0.7, high: 0.7, p_value: 1, verdict: 'not_shown_equivalent' },
    ['0.7 g/L', '0.7 to 0.7 g/L', '1.0000', 'Not shown equivalent'],
  ],
  [
    'on the margin of large recorded values',
    'raw',
    [-0.1, 0.1],
    {
      estimate: 0.09999999997671694,
      low: 0.09999999997671694,
      high: 0.09999999997671694,
      p_value: 0.5,
      verdict: 'not_shown_equivalent',
    },
    [
      '0.09999999997671694 g/L',
      '0.09999999997671694 to 0.09999999997671694 g/L',
      '0.5000',
      'Not shown equivalent · On the margin at recorded precision',
    ],
  ],
  [
    'whose log leaves a ratio margin at its upper end',
    'log',
    [0.5, 2.76],
    {
      estimate: 2.4,
      low: 2.087,
      high: 2.7599999999999993,
      p_value: 0.05000000000000001,
      verdict: 'not_shown_equivalent',
    },
    [
      '2.4 ×',
      '2.087 to 2.759999999999999 ×',
      '0.05000000000000001',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'whose log leaves a ratio margin at a p-value below the test level',
    'log',
    [0.12, 3],
    {
      estimate: 0.14,
      low: 0.12000000000000001,
      high: 0.1633,
      p_value: 0.04999999999999999,
      verdict: 'not_shown_equivalent',
    },
    [
      '0.14 ×',
      '0.12000000000000001 to 0.1633 ×',
      '0.04999999999999999',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'whose log leaves a ratio margin at an end its ratios cannot name',
    'log',
    [0.12, 1.01],
    {
      estimate: 0.348,
      low: 0.12000000000000001,
      high: 1.0099999999999998,
      p_value: 0.05,
      verdict: 'not_shown_equivalent',
    },
    [
      '0.348 ×',
      '0.12000000000000001 to 1.0099999999999998 ×',
      '0.0500',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'one step inside a ratio margin',
    'log',
    [0.5, 2.76],
    {
      estimate: 2.4,
      low: 2.087,
      high: 2.7599999999999993,
      p_value: 0.04999999999999999,
      verdict: 'equivalent',
    },
    ['2.4 ×', '2.087 to 2.759999999999999 ×', '0.04999999999999999', 'Equivalent'],
  ],
  [
    'one step inside a raw margin at the test level',
    'raw',
    [-0.5, 0.5],
    { estimate: 0.4, low: 0.3, high: 0.49999999999999994, p_value: 0.05, verdict: 'equivalent' },
    [
      '0.4 g/L',
      '0.3 to 0.4999999999999999 g/L',
      '0.0500',
      'Equivalent · The TOST interval is strictly inside the margin.',
    ],
  ],
  [
    'on a margin in exponent notation',
    'raw',
    [-9.94e-7, 9.94e-7],
    {
      estimate: 9.939999999999997e-7,
      low: 9.939999999999995e-7,
      high: 9.94e-7,
      p_value: 0.04773298313335456,
      verdict: 'not_shown_equivalent',
    },
    [
      '9.939999999999997e-7 g/L',
      '9.939999999999995e-7 to 9.94e-7 g/L',
      '0.0477',
      'Not shown equivalent · The TOST interval is not strictly inside the margin.',
    ],
  ],
  [
    'one step inside a ratio margin at zero residual error',
    'log',
    [0.8, 1.25],
    {
      estimate: 1.2499999999999998,
      low: 1.2499999999999998,
      high: 1.2499999999999998,
      p_value: 0,
      verdict: 'equivalent',
    },
    [
      '1.2499999999999998 ×',
      '1.2499999999999998 to 1.2499999999999998 ×',
      '< 0.0001',
      'Equivalent',
    ],
  ],
])(
  'prints an equivalence interval %s as its verdict reads it',
  async (_, scale, [low, high], result, texts) => {
    const panel = await renderFit((fit) => {
      const target = {
        response_id: effectsPayload.responses[scale === 'log' ? 1 : 0].response_id,
        factor_id: '00000000-0000-4000-8000-000000000001',
        level: '37',
        reference_level: '30',
      };
      fit.equivalence = [
        {
          target:
            scale === 'log'
              ? { ...target, ratio_low: low, ratio_high: high }
              : { ...target, low, high },
          factor: 'Temperature',
          after_results: false,
          result: { interval_level: 0.9, ...result },
        },
      ];
    }, scale);
    const target = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
    const [estimate, interval, p, verdict] = texts;
    expect(target.getAllByRole('definition').map((item) => item.textContent)).toEqual([
      scale === 'log' ? `${low} to ${high}×` : `${low} to ${high} g/L`,
      estimate,
      interval,
      p,
      verdict,
    ]);
    const scorecard = within(screen.getByRole('region', { name: 'Equivalence across responses' }));
    const row = scorecard.getByRole('row', { name: new RegExp(`${interval} ${verdict}`) });
    expect(within(row).getByRole('cell', { name: estimate })).toBeVisible();
  }
);

it.each([
  [
    'an interval just clear of no change',
    'log',
    { estimate: 1.0498, low: 1.00031, high: 1.1018, resolution_threshold: 1.04962, resolved: true },
    ['×1.0498', '×1.0003 to ×1.102', 'Detected', '×1.0496'],
  ],
  [
    'a ratio below one',
    'log',
    {
      estimate: 0.95256,
      low: 0.90762,
      high: 0.99973,
      resolution_threshold: 1.04951,
      resolved: true,
    },
    ['×0.95256', '×0.9076 to ×0.9997', 'Detected', '×1.0495'],
  ],
  [
    'a ratio whose reciprocal only just clears its threshold',
    'log',
    {
      estimate: 0.66666666666655,
      low: 0.5,
      high: 0.9,
      resolution_threshold: 1.5,
      resolved: true,
    },
    ['×0.6666666666665', '×0.5 to ×0.9', 'Detected', '×1.5'],
  ],
  [
    'a detected ratio whose rounded reciprocal equals its threshold',
    'log',
    {
      estimate: 0.7999999999999999,
      low: 0.65,
      high: 0.98,
      resolution_threshold: 1.25,
      resolved: true,
    },
    ['×0.7999999999999999', '×0.65 to ×0.98', 'Detected', '×1.25'],
  ],
  [
    'an undetected ratio whose rounded reciprocal equals its threshold',
    'log',
    {
      estimate: 1.2499999999999998,
      low: 0.98,
      high: 1.6,
      resolution_threshold: 1.25,
      resolved: false,
    },
    ['×1.2499999999999998', '×0.98 to ×1.6', 'Not detected', '×1.25'],
  ],
  [
    'an interval that covers no change',
    'log',
    {
      estimate: 1.0492,
      low: 0.99996,
      high: 1.1009,
      resolution_threshold: 1.04924,
      resolved: false,
    },
    ['×1.0492', '×0.99996 to ×1.101', 'Not detected', '×1.04924'],
  ],
  [
    'a negative difference beyond its threshold',
    'raw',
    {
      estimate: -0.35004,
      low: -0.70006,
      high: -0.00003,
      resolution_threshold: 0.35001,
      resolved: true,
    },
    ['-0.35004 g/L', '-0.7001 g/L to -3.0e-5 g/L', 'Detected', '0.35001 g/L'],
  ],
  [
    'a decrease exactly on its threshold',
    'log',
    {
      estimate: 0.8187307530779818,
      low: 0.6703200460356393,
      high: 1,
      resolution_threshold: 1.2214027581601699,
      resolved: false,
    },
    ['×0.8187308', '×0.6703 to ×1', 'Not detected', '×1.221403'],
  ],
  [
    'an increase exactly on its threshold',
    'log',
    {
      estimate: 1.2214027581601699,
      low: 1,
      high: 1.4918246976412703,
      resolution_threshold: 1.2214027581601699,
      resolved: false,
    },
    ['×1.221', '×1 to ×1.492', 'Not detected', '×1.221'],
  ],
  [
    'a decrease clear of its threshold',
    'log',
    {
      estimate: 0.7788007830714049,
      low: 0.6376281516217733,
      high: 0.951229424500714,
      resolution_threshold: 1.2214027581601699,
      resolved: true,
    },
    ['×0.7788', '×0.6376 to ×0.9512', 'Detected', '×1.221'],
  ],
  [
    'a decrease whose interval rounds onto no change',
    'log',
    {
      estimate: 0.8187307530779818,
      low: 0.6703200460356393,
      high: 1,
      resolution_threshold: 1.2214027581601699,
      resolved: true,
    },
    ['×0.8187', '×0.6703 to ×1', 'Detected · Decided before rounding', '×1.221'],
  ],
  [
    'an increase that rounds onto its threshold',
    'log',
    {
      estimate: 1.2214027581601699,
      low: 1.0000000000000002,
      high: 1.4918246976412703,
      resolution_threshold: 1.2214027581601699,
      resolved: true,
    },
    ['×1.221', '×1.0000000000000002 to ×1.492', 'Detected · Decided before rounding', '×1.221'],
  ],
  [
    'a change too small for its ratio',
    'log',
    { estimate: 1, low: 1, high: 1, resolution_threshold: 1, resolved: true },
    ['×1', '×1 to ×1', 'Detected · Decided before rounding', '×1'],
  ],
  [
    'a difference that rounds onto its threshold',
    'raw',
    { estimate: 0.2, low: 1e-18, high: 0.4, resolution_threshold: 0.2, resolved: true },
    ['0.2 g/L', '1.0e-18 g/L to 0.4 g/L', 'Detected · Decided before rounding', '0.2 g/L'],
  ],
  [
    'a level whose interval ends on no change',
    'log',
    {
      estimate: 1.2,
      low: 1,
      high: 1.4,
      resolution_threshold: null,
      resolved: true,
      best_call: 'best',
    },
    ['×1.2', '×1 to ×1.4', 'The best', '—'],
  ],
  [
    'an open level whose interval rounds onto no change',
    'log',
    {
      estimate: 1.2,
      low: 1,
      high: 1.4,
      resolution_threshold: null,
      resolved: false,
      best_call: 'could_be_best',
    },
    ['×1.2', '×1 to ×1.4', 'Could be the best · Decided before rounding', '—'],
  ],
] as const)('prints %s as its detection reads it', async (_, scale, change, texts) => {
  const panel = await renderFit((fit) => {
    const effect = fit.effects.find((item) => item.factor === 'Temperature')!;
    fit.effects = [{ ...effect, ...change }];
  }, scale);
  const table = within(panel.getByRole('region', { name: /^Effects for/ }));
  const row = within(table.getByRole('row', { name: /^Temperature/ }));
  const cells = row.getAllByRole('cell').map((cell) => cell.textContent);
  expect(cells.slice(1, 5)).toEqual(texts);
});

it('prints decreases on their thresholds as not beyond them', async () => {
  const widths = Array.from({ length: 40 }, (_, index) => 0.05 * (index + 1));
  const panel = await renderFit((fit) => {
    const effect = fit.effects.find((item) => item.factor === 'Temperature')!;
    fit.effects = widths.map((width, index) => ({
      ...effect,
      level: `T${index}`,
      estimate: Math.exp(-width),
      low: Math.exp(-2 * width),
      high: 1,
      resolution_threshold: Math.exp(width),
      detectable_effect: Math.exp(1.4 * width),
      resolved: false,
    }));
  }, 'log');
  const table = within(panel.getByRole('region', { name: /^Effects for/ }));
  const rows = table.getAllByRole('row', { name: /^Temperature/ });
  expect(rows).toHaveLength(widths.length);
  for (const row of rows) {
    const cells = within(row).getAllByRole('cell');
    const [estimate, threshold] = [cells[1], cells[4]].map((cell) => {
      const [whole, fraction = ''] = cell.textContent!.slice(1).split('.');
      return { digits: BigInt(whole + fraction), places: fraction.length };
    });
    const one = BigInt(10) ** BigInt(estimate.places + threshold.places);
    expect(cells[3]).toHaveTextContent(/^Not detected$/);
    expect(estimate.digits * threshold.digits >= one, row.textContent!).toBe(true);
  }
});

it('prints a detectable effect above the detection threshold and both above no change', async () => {
  const panel = await renderFit((fit) => {
    const effect = fit.effects.find((item) => item.factor === 'Temperature')!;
    fit.effects = [
      {
        ...effect,
        estimate: 1.00003,
        low: 0.99999,
        high: 1.00007,
        resolution_threshold: 1.00004,
        detectable_effect: 1.0000572,
        resolved: false,
      },
    ];
  }, 'log');
  const table = within(panel.getByRole('region', { name: /^Effects for/ }));
  const row = within(table.getByRole('row', { name: /^Temperature/ }));
  const cells = row.getAllByRole('cell').map((cell) => cell.textContent);
  expect(cells.slice(1, 6)).toEqual([
    '×1.00003',
    '×0.99999 to ×1.0001',
    'Not detected',
    '×1.00004',
    '×1.00006',
  ]);
});

it.each([
  [0.0312, true, '0.0312'],
  [0.04996, true, '0.04996'],
  [0.0499999999996, true, '0.0499999999996'],
  [0.049999999999999996, true, '0.049999999999999996'],
  [0.05, false, '0.0500'],
  [0.05004, false, '0.05004'],
  [0.00002, true, '< 0.0001'],
])('prints a term p of %s on its side of the test level', async (p, resolved, text) => {
  const panel = await renderFit((fit) => {
    fit.terms = fit.terms.map((term) =>
      term.factors.join() === 'Temperature' ? { ...term, p_value: p, resolved } : term
    );
    fit.fit_checks.lack_of_fit = {
      sum_of_squares: 0.3,
      df: 1,
      f_statistic: 5.2,
      p_value: p,
      reason: null,
    };
    if (fit.outlier_test.kind !== 'tested') throw new Error('Expected a tested outlier');
    fit.outlier_test.adjusted_p_value = p;
    fit.outlier_test.flagged = resolved;
  });
  const row = within(panel.getByRole('region', { name: 'Terms for Titer' })).getByRole('row', {
    name: /^Temperature \d/,
  });
  expect(within(row).getByRole('cell', { name: text })).toBeVisible();
  expect(panel.getByText('Lack of fit').parentElement).toHaveTextContent(`5.2 · p ${text}`);
  expect(panel.getByText(/outlier at 5%/)).toHaveTextContent(`adjusted p ${text}`);
});
