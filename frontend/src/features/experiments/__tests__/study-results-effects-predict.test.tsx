import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { EffectsFit, EffectsPrediction } from '@/lib/api/endpoints/study-results';
import { EffectsPredict } from '../components/results-effects-predict';
import StudyEffectsPanel from '../components/study-effects-panel';
import { renderStudy, serveCapabilities, versioned } from './api-fixtures';
import { experiment } from './study-results-fixtures';

const PREDICTION = '/api/experiments/{experiment_id}/effects/prediction';
let api: ApiFetchStub;
const queries = () => api.requestsTo('get', PREDICTION).map(({ query }) => query);
/** `read` answers for the response a prediction asks about. */
const servePrediction = (read: (responseId: string | null) => unknown) =>
  api.on('get', PREDICTION, ({ query }) => jsonResponse(read(query.get('response_id'))));

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api, (operation) => operation === 'experiments.design.write');
  api.on('get', PREDICTION, () => new Promise<never>(() => {}));
});

async function predictedResults() {
  await userEvent.click(screen.getByRole('button', { name: 'Predict' }));
  return within(await screen.findByRole('status'));
}

function renderPredict(fit: EffectsFit, effects = effectsPayload, response = effects.responses[0]) {
  return render(<EffectsPredict effects={effects} response={response} fit={fit} />, {
    wrapper: testQueryWrapper(),
  });
}

it.each([true, false])('withholds run bounds for block averages (limit %s)', async (limited) => {
  const { experiment_id: experimentId, factor_ids: factorIds, responses } = effectsPayload;
  const [response] = responses;
  servePrediction(() => ({
    response_id: response.response_id,
    inputs_digest: response.inputs_digest,
    reason: null,
    prediction: {
      coded: { Temperature: 0, IPTG: '0.5' },
      natural: { Temperature: '32', IPTG: '0.5' },
      estimate: 6.8,
      confidence: [6.4, 7.3],
      prediction: null,
      one_sided: null,
      block: 'Average of blocks',
      runs: null,
      runs_per_unit: [1, 1],
      support: {
        status: 'untested',
        message: 'Within tested ranges. Combination untested.',
        leverage: 0.08,
        max_leverage: 0.58,
      },
    },
    limit: limited ? { lower: null, upper: 8.3, verdict: 'unknown', bounds: null } : null,
    blocks_differ: null,
  }));
  const fit = structuredClone(response.fit!);
  fit.factor_coding.Temperature = { kind: 'numeric', center: '31', half_range: '1', unit: '°C' };
  renderPredict(fit);

  const user = userEvent.setup();
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  const temperature = form.getByLabelText('Temperature (°C)');
  await user.clear(temperature);
  await user.type(temperature, '32');
  await user.selectOptions(form.getByRole('combobox', { name: 'IPTG' }), '0.5');
  expect(form.getByRole('combobox', { name: 'Block' })).toHaveDisplayValue('Average of blocks');
  await user.click(form.getByRole('button', { name: 'Predict' }));

  expect(await form.findByText('Within tested ranges. Combination untested.')).toBeVisible();
  expect(form.getByText('95% confidence interval for the mean · 6.4 to 7.3 g/L')).toBeVisible();
  expect(form.getByText('Choose a block to predict one new run.')).toBeVisible();
  expect(form.queryByText(/prediction interval for one new run/)).toBeNull();
  expect(form.queryByText(/each limit at/)).toBeNull();
  const { pathParams, query } = api.lastRequest('get', PREDICTION);
  expect(pathParams).toEqual({ experiment_id: experimentId });
  expect(query.get('response_id')).toBe(response.response_id);
  expect(query.getAll('setting')).toEqual([`${factorIds.Temperature}:32`, `${factorIds.IPTG}:0.5`]);
  expect(query.has('block')).toBe(false);
});

it('omits the block selector and block parameter for a fit without a block term', async () => {
  const [response] = effectsPayload.responses;
  const fit = structuredClone(response.fit!);
  fit.terms = fit.terms.filter((term) => term.factors.length > 0);
  fit.design_points = fit.design_points.map((point) => ({ ...point, block: null }));
  renderPredict(fit);
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  expect(form.queryByRole('combobox', { name: 'Block' })).toBeNull();
  await userEvent.click(form.getByRole('button', { name: 'Predict' }));
  expect(queries()[0].has('block')).toBe(false);
});

it('keeps focus on Predict while the prediction is pending', async () => {
  const [response] = effectsPayload.responses;
  renderPredict(response.fit!);

  const user = userEvent.setup();
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  await user.click(form.getByRole('button', { name: 'Predict' }));

  const pending = await form.findByRole('button', { name: 'Predicting…' });
  expect(pending).toHaveFocus();
  expect(pending).toHaveAttribute('aria-disabled', 'true');
});

function fitWithoutIptg() {
  const fit = structuredClone(effectsPayload.responses[0].fit!);
  fit.setting_factors = fit.factors;
  fit.factors = ['Temperature'];
  fit.margins = fit.margins.filter((item) => item.factor !== 'IPTG');
  return fit;
}

function candidateEffects() {
  const effects = structuredClone(effectsPayload);
  const [response, limited] = effects.responses;
  limited.label = 'Acetate';
  limited.inputs_digest = 'b'.repeat(64);
  const fit = response.fit!;
  fit.factor_coding.Temperature = { kind: 'numeric', center: '31', half_range: '1', unit: '°C' };
  const prediction = {
    estimate: 6.8,
    confidence: [6.4, 7.3],
    prediction: [5.1, 8.6],
    one_sided: [5.5, 8.2],
    block: 'B2',
    runs: 1,
    support: { status: 'tested', leverage: 0.4, max_leverage: 0.6 },
  } satisfies NonNullable<typeof fit.candidates>[number]['prediction'];
  fit.candidates = [
    {
      coded: { Temperature: -0.8, IPTG: '0.5' },
      natural: { Temperature: '30.19999999999999999', IPTG: '0.5' },
      prediction,
      limits: [
        {
          response_id: limited.response_id,
          label: limited.label,
          unit: 'g/L',
          lower: null,
          upper: 8.3,
          verdict: 'pass',
          bounds: [5.5, 8.2],
          prediction,
          reason: null,
        },
      ],
      on_box_face: false,
      on_leverage_boundary: false,
    },
  ];
  return { effects, response, limited, fit, prediction };
}

it('keeps the entered setting but withdraws confirmation after an unrelated study edit', async () => {
  const { effects, response, fit, prediction } = candidateEffects();
  for (const item of effects.responses) item.choices = [];
  fit.cells = [];
  fit.candidates = [];
  api.on('get', '/api/experiments/{experiment_id}/effects', () => effects);
  api.on('get', PREDICTION, () =>
    versioned(
      {
        response_id: response.response_id,
        inputs_digest: response.inputs_digest,
        prediction,
        confirmation: { review_digest: 'c'.repeat(64) },
      },
      effects.record_revision
    )
  );
  const { queryClient } = await renderStudy(<StudyEffectsPanel experiment={experiment} />);
  const user = userEvent.setup();
  const temperature = await screen.findByLabelText('Temperature (°C)');
  await user.clear(temperature);
  await user.type(temperature, '30.2');
  await user.selectOptions(screen.getByLabelText('IPTG'), '0.5');
  await user.selectOptions(screen.getByLabelText('Block'), 'B2');
  await user.click(screen.getByRole('button', { name: 'Predict' }));
  const review = { name: 'Review confirmation run' };
  expect(await screen.findByRole('button', review)).toBeVisible();

  effects.record_revision = '8';
  await act(() => queryClient.refetchQueries());
  await waitFor(() => expect(screen.queryByText('Estimate 6.8 g/L')).toBeNull());
  expect(screen.queryByRole('button', review)).toBeNull();
  expect(screen.getByLabelText('Temperature (°C)')).toHaveDisplayValue('30.2');
  expect(screen.getByLabelText('IPTG')).toHaveDisplayValue('0.5');
  expect(screen.getByLabelText('Block')).toHaveDisplayValue('B2');
  await user.click(screen.getByRole('button', { name: 'Predict' }));
  expect(await screen.findByRole('button', review)).toBeVisible();
});

it('checks the edited settings against the objective and each limited response', async () => {
  const { effects, response, limited, fit, prediction } = candidateEffects();
  servePrediction((id) => {
    const objective = id === response.response_id;
    const target = objective ? response : limited;
    return {
      response_id: target.response_id,
      inputs_digest: target.inputs_digest,
      prediction: {
        ...prediction,
        runs_per_unit: objective ? [1, 1] : [1, 3],
        support: { ...prediction.support, message: 'Run design point.' },
      },
      limit: objective ? null : { lower: null, upper: 8.3, verdict: 'unknown', bounds: [6, 8.4] },
    };
  });
  renderPredict(fit, effects);
  const user = userEvent.setup();
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  const temperature = form.getByLabelText('Temperature (°C)');
  const block = form.getByRole('combobox', { name: 'Block' });
  await user.selectOptions(block, 'B1');
  await user.click(screen.getByRole('button', { name: 'Check settings' }));
  expect(temperature).toHaveFocus();
  expect(temperature).toHaveDisplayValue('30.19999999999999999');
  expect(form.getByRole('combobox', { name: 'IPTG' })).toHaveDisplayValue('0.5');
  expect(block).toHaveDisplayValue('B2');
  expect(form.queryByRole('status')).toBeNull();
  await user.clear(temperature);
  await user.type(temperature, '30.2');
  await user.click(form.getByRole('button', { name: 'Predict' }));

  const results = within(await form.findByRole('status'));
  expect(results.getByRole('heading', { name: 'Titer' })).toBeVisible();
  expect(results.getByRole('heading', { name: 'Acetate' })).toBeVisible();
  expect(
    results.getByText(/Raw scale · arithmetic mean .*equal variance on this scale/)
  ).toBeVisible();
  expect(
    results.getByText(/Log scale · geometric mean .*equal variance on this scale/)
  ).toBeVisible();
  expect(results.getByText(/Pointwise coverage applies to prespecified settings/)).toBeVisible();
  expect(results.getByText(/Unknown.*6 to 8.4 g\/L/)).toBeVisible();
  expect(results.getAllByText('Run design point.')).toHaveLength(2);
  expect(
    results.getByText('95% prediction interval for one new run · 5.1 to 8.6 g/L')
  ).toBeVisible();
  expect(
    results.getByText(/prediction interval for one new unit \(fit uses 1–3 runs per unit\)/)
  ).toBeVisible();
  expect(
    results.getByText(/each limit at 95% for one new unit \(fit uses 1–3 runs per unit\)/)
  ).toBeVisible();
  const sent = queries();
  expect(sent.map((query) => query.get('response_id'))).toEqual([
    response.response_id,
    limited.response_id,
  ]);
  for (const query of sent) {
    expect(query.get('block')).toBe('B2');
    expect(query.getAll('setting')).toEqual([
      `${effects.factor_ids.Temperature}:30.2`,
      `${effects.factor_ids.IPTG}:0.5`,
    ]);
  }
  await user.selectOptions(block, 'B1');
  expect(form.queryByRole('status')).toBeNull();
});

it('checks every limited response after the search finds no candidate', async () => {
  const { effects, response, limited, fit, prediction } = candidateEffects();
  fit.candidates = [];
  fit.candidate_refusal = {
    reason: 'no_feasible_setting',
    response_labels: [limited.label],
    limited_response_ids: [limited.response_id],
  };
  servePrediction((id) => {
    const target = id === response.response_id ? response : limited;
    return {
      response_id: target.response_id,
      inputs_digest: target.inputs_digest,
      prediction,
      limit:
        target === limited ? { lower: null, upper: 5, verdict: 'fail', bounds: [5.5, 8.2] } : null,
    };
  });
  renderPredict(fit, effects);
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Block' }), 'B1');
  const results = await predictedResults();
  expect(results.getByRole('heading', { name: 'Titer' })).toBeVisible();
  expect(results.getByRole('heading', { name: 'Acetate' })).toBeVisible();
  expect(results.getByText(/Fail.*5.5 to 8.2 g\/L/)).toBeVisible();
});

it('withholds results when a limited response changed since the fit', async () => {
  const { effects, response, limited, fit } = candidateEffects();
  servePrediction((id) => {
    return {
      response_id: id,
      inputs_digest: response.inputs_digest,
      limit:
        id === limited.response_id
          ? { lower: null, upper: 8.3, verdict: 'pass', bounds: [5.5, 8.2] }
          : null,
    };
  });
  renderPredict(fit, effects);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Predict' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Reload Effects');
  expect(screen.queryByRole('status')).toBeNull();
});

it('marks extrapolation when the prediction bounds alone would pass', async () => {
  const [response] = effectsPayload.responses;
  servePrediction(() => ({
    response_id: response.response_id,
    inputs_digest: response.inputs_digest,
    prediction: {
      estimate: 6.8,
      confidence: [6.4, 7.3],
      prediction: [5.1, 8.6],
      support: { status: 'hidden_extrapolation', message: 'Hidden extrapolation.' },
    },
    limit: { lower: null, upper: 8.3, verdict: 'pass', bounds: [5.5, 8.2] },
  }));
  renderPredict(response.fit!);
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Block' }), 'B1');
  const results = await predictedResults();
  expect(results.getByText('Hidden extrapolation.')).toBeVisible();
  expect(results.getByText(/Outside model support.*5.5 to 8.2 g\/L/)).toBeVisible();
});

it.each([
  {
    levels: ['0.5', '-2', '-9', '0.25', '0.249999999999999999'],
    ordered: ['-9', '-2', '0.249999999999999999', '0.25', '0.5'],
  },
  {
    levels: ['１１', '３', '3', '٣', '२.५', '-０.１'],
    ordered: ['-０.１', '२.५', '3', '٣', '３', '１１'],
  },
  {
    levels: ['1_1', '5', '+2.0_1', '1e-٢'],
    ordered: ['1e-٢', '+2.0_1', '5', '1_1'],
  },
  {
    levels: ['2', '11', '1e1000000000000000000'],
    ordered: ['11', '1e1000000000000000000', '2'],
  },
  {
    levels: ['sample 9', 'sample 10', 'Sample 2', '1.0'],
    ordered: ['1.0', 'Sample 2', 'sample 10', 'sample 9'],
  },
])('orders excluded levels like the fitted margins for $levels', ({ levels, ordered }) => {
  const fit = fitWithoutIptg();
  fit.design_points = levels.map((level) => ({ ...fit.design_points[0], levels: ['30', level] }));
  renderPredict(fit);
  const select = screen.getByRole('combobox', { name: 'IPTG' });
  const options = within(select).getAllByRole('option') as HTMLOptionElement[];
  expect(options.map((option) => option.value).filter(Boolean)).toEqual(ordered);
});

it('offers every planned level when a categorical factor has no fitted margin', async () => {
  const fit = fitWithoutIptg();
  renderPredict(fit);
  const user = userEvent.setup();
  await user.selectOptions(screen.getByRole('combobox', { name: 'IPTG' }), '0.5');
  await user.click(screen.getByRole('button', { name: 'Predict' }));
  expect(queries()[0].getAll('setting')).toContain('ffffffff-1111-4222-8333-555555555552:0.5');
});

it('prints a predicted setting on the side of the declared limit that its verdict needs', async () => {
  const { effects, response, limited, fit, prediction } = candidateEffects();
  servePrediction((id) => {
    const target = id === response.response_id ? response : limited;
    return {
      response_id: target.response_id,
      inputs_digest: target.inputs_digest,
      prediction:
        target === limited
          ? {
              ...prediction,
              runs_per_unit: [1, 1],
              estimate: 8.2996,
              confidence: [8.1, 8.29987],
              one_sided: [7.9, 8.4],
            }
          : { ...prediction, runs_per_unit: [1, 1] },
      limit:
        target === limited
          ? { lower: null, upper: 8.29951, verdict: 'unknown', bounds: [7.9, 8.4] }
          : null,
    };
  });
  renderPredict(fit, effects);
  const results = await predictedResults();
  expect(results.getByText('Estimate 8.2996 g/L')).toBeVisible();
  expect(
    results.getByText('95% confidence interval for the mean · 8.1 to 8.2999 g/L')
  ).toBeVisible();
  expect(
    results.getByText(
      'Unknown · < 8.29951 g/L · each limit at 95% for one new run · 7.9 to 8.4 g/L'
    )
  ).toBeVisible();
});

type PredictionChange = Partial<Pick<EffectsPrediction, 'limit' | 'blocks_differ'>> & {
  prediction?: Partial<NonNullable<EffectsPrediction['prediction']>>;
};

it('qualifies the main-effects center mean even when fit checks raise no warning', async () => {
  const results = await predicted(
    { prediction: { coded: { Temperature: 0, IPTG: '0.5' } } },
    { model: 'main_effects', warnings: [] }
  );
  expect(
    results.getByText(/curvature can bias the center mean even without a warning/)
  ).toBeVisible();
  expect(results.getByText('95% confidence interval for the mean · 6.4 to 7.3 g/L')).toBeVisible();
  expect(
    results.getByText('95% prediction interval for one new run · 5.1 to 8.6 g/L')
  ).toBeVisible();
});

async function predicted(
  { prediction: forecast, ...result }: PredictionChange,
  changes: Partial<EffectsFit> = {}
) {
  const { effects, response, fit, prediction } = candidateEffects();
  Object.assign(fit, { candidates: [] }, changes);
  servePrediction(() => ({
    response_id: response.response_id,
    inputs_digest: response.inputs_digest,
    prediction: { ...prediction, runs_per_unit: [1, 1], ...forecast },
    ...result,
  }));
  renderPredict(fit, effects);
  return await predictedResults();
}

it.each([
  {
    estimate: 10.0004,
    confidence: [10.0002, 10.0006],
    prediction: [10.0001, 10.0007],
    one_sided: [10.00016, 10.00064],
  },
  {
    estimate: 10.007,
    confidence: [10.003, 10.011],
    prediction: [10.001, 10.013],
    one_sided: [10.002, 10.012],
  },
] satisfies NonNullable<PredictionChange['prediction']>[])(
  'nests the bounds printed around $estimate',
  async (forecast) => {
    const results = await predicted({
      prediction: forecast,
      limit: { lower: null, upper: 11, verdict: 'pass', bounds: forecast.one_sided },
    });
    const { estimate, confidence, prediction: interval, one_sided } = forecast;
    expect(results.getByText(`Estimate ${estimate} g/L`)).toBeVisible();
    expect(results.getByText(/^95% confidence/)).toHaveTextContent(
      `${confidence.join(' to ')} g/L`
    );
    expect(results.getByText(/^95% prediction/)).toHaveTextContent(`${interval.join(' to ')} g/L`);
    expect(results.getByText(/^Pass · < 11 g\/L/)).toHaveTextContent(
      `${one_sided.join(' to ')} g/L`
    );
  }
);

it.each([
  [
    { difference: null, ratio: 1.00003, residual_sd_multiple: 1.00004 },
    0.00002999955,
    'a factor of 1.00003 (1.00004 times the residual SD)',
  ],
  [
    { difference: null, ratio: 1, residual_sd_multiple: null },
    0,
    'a factor that rounds to 1 with zero residual variation',
  ],
  [
    { difference: 2.00006, ratio: null, residual_sd_multiple: 1.00003 },
    2,
    '2.0001 g/L (1.00003 times the residual SD)',
  ],
])('prints the block difference %j above a residual SD of %s', async (spread, sd, text) => {
  const results = await predicted({ blocks_differ: spread }, { residual_sd: sd });
  expect(results.getByText(/^Blocks differ/)).toHaveTextContent(`Blocks differ by ${text}`);
});
