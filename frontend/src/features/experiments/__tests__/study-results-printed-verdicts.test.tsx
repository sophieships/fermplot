import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { renderEffects } from './study-results-harness';

type Candidate = NonNullable<EffectsFit['candidates']>[number];
type Verdict = Candidate['limits'][number]['verdict'];
type Confirmation = NonNullable<EffectsFit['confirmations']>[number];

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
    'a pass just under the limit',
    [null, 40],
    'pass',
    38.4,
    [36.8, 39.9996],
    ['38.4', '36.8 to 39.9996', '< 40'],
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
] as const)('prints a new run that %s an inclusive limit (%s)', async (_, value, verdict, text) => {
  const limit = { lower: 271.5, upper: null, verdict };
  const panel = await renderFit((fit) => {
    fit.confirmations = [confirmation(value, [0.1, 278], true, limit)];
  });
  expect(panel.getByRole('columnheader', { name: 'Limit ≥ 271.5 g/L' })).toBeVisible();
  expect(panel.getByRole('row', { name: `New run ${text} g/L ${verdict}` })).toBeVisible();
});

it('prints a mean outside its prediction interval outside it', async () => {
  const limit = { lower: 5, upper: null, verdict: 'pass' as const };
  const panel = await renderFit((fit) => {
    const group = confirmation(12.2633, [6.407, 12.2567], false, limit);
    fit.confirmations = [{ ...group, runs: [{ ...group.runs[0], value: 12 }] }];
  });
  const section = within(panel.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getByText('Outside')).toBeVisible();
  expect(section.getByText('12.263 g/L')).toBeVisible();
  expect(section.getByText('6.407 to 12.257 g/L')).toBeVisible();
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

it.each([[0.04996, true, '0.04996']])(
  'prints a term p of %s on its side of the test level',
  async (p, resolved, text) => {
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
  }
);
