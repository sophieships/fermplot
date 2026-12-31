import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import {
  confirmation,
  type EquivalenceCase,
  equivalence,
  limitedCandidate,
} from './printed-verdict-fixtures';
import { renderEffects } from './study-results-harness';

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Verdict = Candidate['limits'][number]['verdict'];

async function renderFit(change: (fit: EffectsFit) => void, scale: 'raw' | 'log' = 'raw') {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[scale === 'log' ? 1 : 0];
  const fit = response.fit!;
  change(fit);
  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderEffects(effects);
  if (scale === 'log') await userEvent.click(screen.getByRole('radio', { name: 'Titer (log)' }));
  return within(screen.getByRole('region', { name: `Effects of ${response.label}` }));
}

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
    'a pass just under the limit',
    [null, 40],
    'pass',
    38.4,
    [36.8, 39.9996],
    ['38.4', '36.8 to 39.9996', '< 40'],
  ],
  [
    'a limit of five figures',
    [23.781, null],
    'unknown',
    24.4,
    [23.7805, 25],
    ['24.4', '23.78 to 25', '> 23.781'],
  ],
  [
    'a negative range',
    [-0.12154, 0.1216],
    'unknown',
    -0.05,
    [-0.121544, 0.03],
    ['-0.05', '-0.121544 to 0.03', '-0.12154 to 0.1216'],
  ],
])(
  'prints a proposed setting beside its limit: %s',
  async (_, [lower, upper], verdict, estimate, bounds, [estimateText, boundsText, limitText]) => {
    const panel = await renderFit((fit) => {
      fit.candidates = [
        limitedCandidate(
          { estimate, confidence: bounds, prediction: bounds, one_sided: bounds },
          { lower, upper, verdict }
        ),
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
  const panel = await renderFit((fit) => {
    fit.candidates = [
      limitedCandidate(
        {
          estimate: 10.0004,
          confidence: [10.0002, 10.0006],
          prediction: [10.0001, 10.0007],
          one_sided: [10.00016, 10.00064],
        },
        { lower: null, upper: 11, verdict: 'pass' }
      ),
    ];
  });
  const [forecast, , judged] = within(panel.getByRole('row', { name: /^Acetate/ })).getAllByRole(
    'cell'
  );
  expect(within(forecast).getByText('10.0004 g/L')).toBeVisible();
  expect(within(forecast).getByText('10.00016 to 10.00064 g/L')).toBeVisible();
  expect(judged).toHaveTextContent('pass10.00016 to 10.00064 g/L');
});

it('prints a new run that fails just below an inclusive limit', async () => {
  const limit = { lower: 271.5, upper: null, verdict: 'fail' as const };
  const panel = await renderFit((fit) => {
    fit.confirmations = [confirmation(271.46, [0.1, 278], true, limit)];
  });
  expect(panel.getByRole('columnheader', { name: 'Limit ≥ 271.5 g/L' })).toBeVisible();
  expect(panel.getByRole('row', { name: 'New run 271.46 g/L fail' })).toBeVisible();
});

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

it.each<EquivalenceCase>([
  [
    'inside a raw margin',
    'raw',
    [-1.5, 1.5],
    [0.5333, -0.4332, 1.49993, 0.04996],
    'equivalent',
    ['0.5333', '-0.4332', '1.4999', '0.04996', 'Equivalent'],
  ],
  [
    'across a negative end printed in full',
    'raw',
    [-0.12154, 0.1216],
    [-0.0758, -0.121544, -0.03006, 0.05002],
    'not_shown_equivalent',
    ['-0.0758', '-0.121544', '-0.03006', '0.05002', 'Not shown equivalent'],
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
    'whose log leaves a ratio margin at its upper end',
    'log',
    [0.5, 2.76],
    [2.4, 2.087, 2.7599999999999993, 0.05000000000000001],
    'not_shown_equivalent',
    [
      '2.4',
      '2.087',
      '2.759999999999999',
      '0.05000000000000001',
      'Not shown equivalent · Before rounding, the TOST interval is not strictly inside the margin.',
    ],
  ],
])('prints an equivalence interval %s as its verdict reads it', async (...row) => {
  const [, scale, margin, , , [estimate, low, high, p, verdict]] = row;
  const { response_id } = effectsPayload.responses[scale === 'log' ? 1 : 0];
  const panel = await renderFit((fit) => {
    fit.equivalence = [equivalence(row, response_id)];
  }, scale);
  const target = within(panel.getByText('Temperature 37 vs 30').closest('li')!);
  const unit = scale === 'log' ? '×' : 'g/L';
  const interval = `${low} to ${high} ${unit}`;
  expect(target.getAllByRole('definition').map((item) => item.textContent)).toEqual([
    `${margin.join(' to ')}${scale === 'log' ? '×' : ' g/L'}`,
    `${estimate} ${unit}`,
    interval,
    p,
    verdict,
  ]);
  const scorecard = within(screen.getByRole('region', { name: 'Equivalence across responses' }));
  const cells = scorecard.getByRole('row', { name: new RegExp(`${interval} ${verdict}`) });
  expect(within(cells).getByRole('cell', { name: `${estimate} ${unit}` })).toBeVisible();
});

it.each([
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

it('prints a term p just under the test level on its side of it', async () => {
  const panel = await renderFit((fit) => {
    fit.terms = fit.terms.map((term) =>
      term.factors.join() === 'Temperature' ? { ...term, p_value: 0.04996, resolved: true } : term
    );
    fit.fit_checks.lack_of_fit = {
      sum_of_squares: 0.3,
      df: 1,
      f_statistic: 5.2,
      p_value: 0.04996,
      reason: null,
    };
    if (fit.outlier_test.kind !== 'tested') throw new Error('Expected a tested outlier');
    fit.outlier_test.adjusted_p_value = 0.04996;
    fit.outlier_test.flagged = true;
  });
  const row = within(panel.getByRole('region', { name: 'Terms for Titer' })).getByRole('row', {
    name: /^Temperature \d/,
  });
  expect(within(row).getByRole('cell', { name: '0.04996' })).toBeVisible();
  expect(panel.getByText('Lack of fit').parentElement).toHaveTextContent('5.2 · p 0.04996');
  expect(panel.getByText(/outlier at 5%/)).toHaveTextContent('adjusted p 0.04996');
});
