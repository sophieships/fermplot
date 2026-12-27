import { screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import type { EffectsFit } from '@/lib/api/endpoints/study-results';
import { EffectsEvidenceSchema } from '@/lib/validation/effects-evidence.schema';
import { EffectsView } from '../components/results-effects';

vi.mock('@/hooks/use-analysis-choices', () => ({
  useAnalysisChoices: () => ({ data: undefined }),
}));

it('labels a failed limit and its one-sided bounds with the limited response’s own fitted unit', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  const fit = response.fit!;
  fit.candidates = [
    {
      coded: { Temperature: '30', IPTG: '0.1' },
      natural: { Temperature: '30', IPTG: '0.1' },
      prediction: {
        estimate: 8,
        confidence: [7, 9],
        prediction: [6, 10],
        one_sided: [6.5, 9.5],
        support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
        runs: 1,
        block: null,
      },
      limits: [
        {
          response_id: '381737ce-0f38-4152-9bd9-7ce83fd316d7',
          label: 'Acetate',
          unit: 'g/L',
          lower: null,
          upper: 2,
          verdict: 'fail',
          bounds: [2.05, 2.35],
          prediction: {
            runs_per_unit: [6, 6],
            estimate: 2.2,
            confidence: [2.15, 2.25],
            prediction: [1.9, 2.5],
            one_sided: [2.05, 2.35],
            support: { status: 'tested', leverage: 0.5, max_leverage: 0.7 },
            runs: 1,
            block: null,
          },
          reason: null,
        },
      ],
      on_leverage_boundary: false,
      on_box_face: false,
    },
  ];

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Candidate for confirmation' }));
  expect(section.getByText(/Confirm search winners independently/)).toBeVisible();
  expect(section.getByRole('row', { name: /Titer/ })).toHaveTextContent(
    '95% bounds for one new run'
  );
  const acetate = within(section.getByRole('row', { name: /Acetate/ }));
  const [prediction, , verdict] = acetate.getAllByRole('cell');
  expect(within(prediction).getByText('2.2 g/L')).toBeVisible();
  expect(prediction).toHaveTextContent('95% one-sided bounds for one new group average (6 runs)');
  expect(within(prediction).getByText('2.05 to 2.35 g/L')).toBeVisible();
  expect(within(verdict).getByText('fail')).toBeVisible();
  expect(within(verdict).getByText('2.05 to 2.35 g/L')).toBeVisible();
});

it('identifies each block even when the settings coincide', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  const fit = response.fit!;
  for (const unit of fit.units) unit.value_count = 2;
  fit.candidates = ['early', 'late'].map((block, index) => ({
    coded: { Temperature: '30', IPTG: '0.1' },
    natural: { Temperature: '30', IPTG: '0.1' },
    prediction: {
      block,
      estimate: 8 + index,
      confidence: [7, 10],
      prediction: [6, 11],
      one_sided: [6.5, 10.5],
      support: { status: 'untested', leverage: 0.4, max_leverage: 0.6 },
      runs: 1,
    },
    limits: [],
    on_leverage_boundary: false,
    on_box_face: false,
  }));
  fit.candidate_refusal = {
    reason: 'no_feasible_setting',
    response_labels: ['Acetate'],
    blocks: ['overnight'],
  };
  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Candidate for confirmation' }));
  for (const [block, estimate] of [
    ['early', '8 g/L'],
    ['late', '9 g/L'],
  ]) {
    expect(section.getByText(block)).toBeVisible();
    const table = section.getByRole('table', { name: `Candidate predictions for block ${block}` });
    expect(within(table).getByText(estimate)).toBeVisible();
    expect(table).toHaveTextContent('95% bounds for one new group average (2 runs)');
  }
  expect(
    section.getByText(
      'The search found no supported candidate that meets the limit for Acetate in block overnight.'
    )
  ).toBeVisible();
});

it('distinguishes unlabeled runs from a failed search in a named block', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  response.fit!.candidate_refusal = {
    reason: 'execution_block_required',
    response_labels: ['Acetate', 'Titer'],
    blocks: ['late'],
  };

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = screen.getByRole('region', { name: 'Candidate for confirmation' });
  expect(section).toHaveTextContent('Give unlabeled runs a block label to predict one new run.');
  expect(section).toHaveTextContent(
    'The search found no supported candidate that meets the limits for Acetate, Titer in block late.'
  );
});

it.each([
  ['execution_block_required', 'Give unlabeled runs a block label to predict one new run.'],
  ['limited_response_not_fitted', 'Could not fit Max methanol for the candidate search.'],
  [
    'no_feasible_setting',
    'The search found no supported setting that meets the limit for Max methanol.',
  ],
  [
    'prediction_interval_too_wide',
    'The prediction interval for one new unit cannot fit inside the required range for Max methanol.',
  ],
  [
    'prediction_out_of_bounds',
    'An optimum that meets the limit for Max methanol has a prediction or interval that exceeds the supported numeric range.',
  ],
] as const)('shows the %s search refusal in the candidate section', async (reason, message) => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  response.fit!.candidates = [];
  response.fit!.candidate_refusal = { reason, response_labels: ['Max methanol'] };

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Candidate for confirmation' }));
  expect(section.getByText(message)).toBeVisible();
});

it.each<{ refusal: NonNullable<EffectsFit['candidate_refusal']>; message: string }>([
  {
    refusal: { reason: 'prediction_out_of_bounds', response_labels: [] },
    message: 'An optimum has a prediction or interval that exceeds the supported numeric range.',
  },
  {
    refusal: {
      reason: 'prediction_out_of_bounds',
      response_labels: ['Acetate'],
      blocks: ['cold'],
      out_of_bounds_blocks: ['early', 'late'],
    },
    message:
      'An optimum that meets the limit for Acetate in blocks early, late has a prediction or interval that exceeds the supported numeric range. The search found no supported candidate that meets the limit for Acetate in block cold.',
  },
  {
    refusal: {
      reason: 'execution_block_required',
      response_labels: [],
      out_of_bounds_blocks: ['late'],
    },
    message:
      'Give unlabeled runs a block label to predict one new run. An optimum in block late has a prediction or interval that exceeds the supported numeric range.',
  },
])(
  'separates an unrepresentable optimum from an infeasible block: $refusal.reason, $refusal.out_of_bounds_blocks',
  async ({ refusal, message }) => {
    const effects = structuredClone(effectsPayload);
    const response = effects.responses[0];
    response.fit!.candidates = undefined;
    response.fit!.candidate_refusal = refusal;
    expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
    await renderAt('/', <EffectsView effects={effects} />);
    const section = within(screen.getByRole('region', { name: 'Candidate for confirmation' }));
    expect(section.getByText(message)).toBeVisible();
    expect(section.queryByRole('table')).toBeNull();
  }
);

it('identifies the fitted units that made each range too narrow', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  response.fit!.candidate_refusal = {
    reason: 'prediction_interval_too_wide',
    response_labels: ['Acetate', 'Methanol'],
    response_runs_per_unit: [
      [2, 6],
      [1, 1],
    ],
  };
  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = screen.getByRole('region', { name: 'Candidate for confirmation' });
  expect(section).toHaveTextContent(
    'one new group average (fit uses 2–6 runs per unit) cannot fit inside the required range for Acetate'
  );
  expect(section).toHaveTextContent(
    'one new run cannot fit inside the required range for Methanol'
  );
});

it('distinguishes a single held-out run from the fitted group averages and explains missing verdicts', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  const fit = response.fit!;
  for (const unit of fit.units) unit.value_count = 2;
  const group = {
    natural: { Temperature: '30', IPTG: '0.1' },
    coded: { Temperature: '30', IPTG: '0.1' },
    block: 'early',
    prediction: {
      estimate: 6,
      support: { status: 'tested', leverage: 0.375, max_leverage: 0.5 },
      interval: [5, 7],
    },
    m: 1,
    units: 1,
    observed_runs_per_unit: [1, 1],
    grouped_units: true,
    mean: 8,
    inside: false,
    runs: [
      { run_id: '00000000-0000-4000-8000-000000000011', run_name: 'Trial', value: 8, limits: [] },
    ],
    reason: null,
  } satisfies NonNullable<typeof fit.confirmations>[number];
  fit.confirmations = [
    group,
    {
      ...group,
      block: 'late',
      m: 0,
      units: null,
      observed_runs_per_unit: undefined,
      mean: null,
      prediction: null,
      inside: null,
      runs: [
        {
          run_id: '00000000-0000-4000-8000-000000000012',
          run_name: 'Repeat',
          value: null,
          limits: [],
        },
      ],
      reason: 'censored_result',
    },
    {
      ...group,
      block: 'final',
      observed_runs_per_unit: undefined,
      mean: null,
      inside: null,
      runs: [
        { run_id: '00000000-0000-4000-8000-000000000013', run_name: 'Final', value: 0, limits: [] },
      ],
      reason: 'non_positive_response',
    },
  ];
  response.scale = 'log';
  fit.scale = 'log';
  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getAllByText('95% for one group average (2 runs)')).toHaveLength(2);
  expect(section.getByText('Outside')).toBeVisible();
  expect(section.getByText('This check uses one run. The fit used 2 runs per unit.')).toBeVisible();
  expect(section.getByText('Unavailable')).toBeVisible();
  expect(section.getByText(/A censored reading may not be the final response/)).toBeVisible();
  expect(
    section.getByText('A zero or negative value prevents a log-scale comparison.')
  ).toBeVisible();
});

it.each([
  [[1, 1], [2], 'Unit sizes differ · Observed 2 runs per unit · Fitted 1 run per unit'],
  [[2, 2], [1, 1], 'Unit sizes differ · Observed 1 run per unit · Fitted 2 runs per unit'],
  [[2, 2], [6], 'Unit sizes differ · Observed 6 runs per unit · Fitted 2 runs per unit'],
  [[2, 2], [2, 1], 'Unit sizes vary · Observed 1–2 runs per unit · Fitted 2 runs per unit'],
  [[1, 3], [2, 2], 'Unit sizes vary · Observed 2 runs per unit · Fitted 1–3 runs per unit'],
  [[2, 6], [2, 6], 'Unit sizes vary · Observed 2–6 runs per unit · Fitted 2–6 runs per unit'],
  [[2, 2], [2, 2], null],
] as const)(
  'compares fitted sizes %j with observed sizes %j',
  async (fitted, observed, warning) => {
    const effects = structuredClone(effectsPayload);
    const response = effects.responses[0];
    const fit = response.fit!;
    fit.units.forEach((unit, i) => {
      unit.value_count = fitted[i % 2];
    });
    const m = observed.reduce<number>((sum, count) => sum + count, 0);
    fit.confirmations = [
      {
        natural: { Temperature: '30', IPTG: '0.1' },
        coded: { Temperature: '30', IPTG: '0.1' },
        block: 'early',
        prediction: {
          estimate: 6,
          support: { status: 'tested', leverage: 0.375, max_leverage: 0.5 },
          interval: [5, 7],
        },
        m,
        units: observed.length,
        observed_runs_per_unit: [Math.min(...observed), Math.max(...observed)],
        grouped_units: true,
        mean: 6,
        inside: true,
        runs: Array.from({ length: m }, (_, i) => ({
          run_id: `00000000-0000-4000-8000-00000000001${i}`,
          run_name: `Trial ${i}`,
          value: 6,
          limits: [],
        })),
        reason: null,
      },
    ];
    expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
    await renderAt('/', <EffectsView effects={effects} />);
    const section = within(screen.getByRole('region', { name: 'Confirmation runs' }));
    expect(section.getByText('Inside')).toBeVisible();
    if (warning) expect(section.getByText(warning)).toBeVisible();
    else {
      expect(section.getByText('95% for the mean of 2 group averages (2 runs each)')).toBeVisible();
      expect(section.queryByText(/Unit sizes/)).toBeNull();
    }
  }
);

it('shows the confirmation interval for the current runs and the result of each run', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  response.fit!.confirmations = [
    {
      natural: { Temperature: '30', IPTG: '0.1' },
      coded: { Temperature: '30', IPTG: '0.1' },
      block: 'late',
      prediction: {
        estimate: 6.538,
        support: { status: 'tested', leverage: 0.375, max_leverage: 0.5 },
        interval: [6.373292, 6.702572],
      },
      m: 2,
      units: 2,
      grouped_units: false,
      mean: 6.56,
      inside: true,
      runs: [
        {
          run_id: '00000000-0000-4000-8000-000000000011',
          run_name: 'Confirmation A',
          value: 6.5,
          limits: [{ lower: 6.5, upper: null, verdict: 'pass' }],
        },
        {
          run_id: '00000000-0000-4000-8000-000000000012',
          run_name: 'Confirmation B',
          value: 6.62,
          limits: [{ lower: 6.5, upper: null, verdict: 'pass' }],
        },
        {
          run_id: '00000000-0000-4000-8000-000000000013',
          run_name: 'Confirmation C',
          value: null,
          limits: [{ lower: 6.5, upper: null, verdict: 'unknown' }],
        },
      ],
      reason: null,
    },
  ];

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getByText('late')).toBeVisible();
  expect(section.getByText('6.56 g/L')).toBeVisible();
  expect(section.getByText('95% for the mean of 2 runs')).toBeVisible();
  expect(section.getByText('6.373 to 6.703 g/L')).toBeVisible();
  expect(section.getByText('Inside')).toBeVisible();
  expect(section.getByRole('columnheader', { name: 'Limit ≥ 6.5 g/L' })).toBeVisible();
  expect(section.getByRole('row', { name: 'Confirmation A 6.5 g/L pass' })).toBeVisible();
  expect(section.getByRole('row', { name: 'Confirmation C Unknown unknown' })).toBeVisible();
  expect(screen.getByText('1 fit withheld')).toBeVisible();
  expect(
    screen.getByText(/Confirmation limits across responses · 2 pass · 0 fail · 1 unknown/)
  ).toBeVisible();
});

it('shows the confirmation estimate and support when the interval is unavailable', async () => {
  const effects = structuredClone(effectsPayload);
  const response = effects.responses[0];
  response.fit!.factor_coding.Temperature = {
    kind: 'numeric',
    center: '30',
    half_range: '7.5',
    unit: '°C',
  };
  response.fit!.confirmations = [
    {
      natural: { Temperature: '3000000', IPTG: '0.1' },
      coded: { Temperature: 399996, IPTG: '0.1' },
      block: null,
      prediction: {
        estimate: 3,
        support: {
          status: 'outside_range',
          leverage: 1000000,
          max_leverage: 0.5,
          factors: ['Temperature'],
        },
        interval: null,
      },
      m: 1,
      units: 1,
      grouped_units: false,
      mean: 4,
      inside: null,
      runs: [
        {
          run_id: '00000000-0000-4000-8000-000000000011',
          run_name: 'Confirmation A',
          value: 4,
          limits: [],
        },
      ],
      reason: 'prediction_out_of_bounds',
    },
  ];

  expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
  await renderAt('/', <EffectsView effects={effects} />);
  const section = within(screen.getByRole('region', { name: 'Confirmation runs' }));
  expect(section.getByText('3 g/L')).toBeVisible();
  expect(section.getByText('Outside tested ranges or combinations: Temperature')).toBeVisible();
  expect(
    section.getByText('The interval is outside the range the response scale can represent.')
  ).toBeVisible();
  expect(section.getByText('Unavailable')).toBeVisible();
});

it.each(['future', null])(
  'keeps observations and explains the missing interval for %s',
  async (block) => {
    const effects = structuredClone(effectsPayload);
    const response = effects.responses[0];
    response.fit!.confirmations = [
      {
        natural: { Temperature: '30', IPTG: '0.1' },
        coded: { Temperature: '30', IPTG: '0.1' },
        block,
        prediction: null,
        m: 2,
        units: 2,
        grouped_units: false,
        mean: 5.2,
        inside: null,
        runs: [5.1, 5.3].map((value, index) => ({
          run_id: `00000000-0000-4000-8000-00000000001${index}`,
          run_name: `Confirmation ${index + 1}`,
          value,
          limits: [{ lower: 5, upper: null, verdict: 'pass' }],
        })),
        reason: 'execution_block_not_fitted',
      },
    ];
    expect(EffectsEvidenceSchema.safeParse(response).success).toBe(true);
    await renderAt('/', <EffectsView effects={effects} />);
    const section = within(screen.getByRole('region', { name: 'Confirmation runs' }));
    if (block) expect(section.getByText(block)).toBeVisible();
    expect(section.getByText('5.2 g/L')).toBeVisible();
    expect(section.getByRole('row', { name: 'Confirmation 1 5.1 g/L pass' })).toBeVisible();
    expect(section.getByText('Unavailable')).toBeVisible();
    expect(section.getByText('These runs do not identify a block used in the fit.')).toBeVisible();
  }
);
