import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { commandReceipt } from '@/__tests__/command-receipt';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { Confirmation } from '@/lib/api/endpoints/experiment-confirmations';
import type { EffectsPrediction } from '@/lib/api/endpoints/study-results';
import StudyEffectsPanel from '../components/study-effects-panel';
import { experiment, ids } from './study-results-fixtures';

const access = vi.hoisted(() => ({ role: 'scientist', canWrite: true }));
const signedInAs = () => ({ role: access.role });
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: (name: string) => name === 'experiments.design.write' && access.canWrite,
    retains: () => false,
  }),
}));

const [response] = effectsPayload.responses;
const { Temperature, IPTG } = effectsPayload.factor_ids;
const etag = `"experiment:${experiment.id}:7"`;
const path = `/api/experiments/${experiment.id}/effects`;
const setting = '30.000000000000000001';
const result = {
  response_id: response.response_id,
  inputs_digest: response.inputs_digest,
  prediction: {
    runs_per_unit: [1, 1],
    runs: 1,
    block: 'B1',
    natural: { Temperature: setting, IPTG: '0.1' },
    coded: { Temperature: -1, IPTG: '0.1' },
    estimate: 6.8,
    confidence: [6.4, 7.3],
    prediction: [5.1, 8.6],
    one_sided: [5.5, 8.2],
    support: {
      status: 'hidden_extrapolation',
      message: 'Hidden extrapolation.',
      leverage: 0.8,
      max_leverage: 0.5,
    },
  },
  confirmation: {
    review_digest: 'c'.repeat(64),
    response_label: 'Titer',
    method: 'max:v1',
    factor_values: [
      {
        factor_id: Temperature,
        factor_name: 'Temperature',
        factor_version_id: Temperature,
        value_numeric: setting,
        value_categorical: null,
        unit_id: ids.unit,
        unit_symbol: '°C',
        dimensionless: false,
      },
      {
        factor_id: IPTG,
        factor_name: 'IPTG',
        factor_version_id: IPTG,
        value_numeric: null,
        value_categorical: '0.1',
        unit_id: null,
        unit_symbol: null,
        dimensionless: false,
      },
    ],
    output_unit: response.output_unit,
    output_dimensionless: false,
    balance_unit: null,
    scale: 'raw',
    model: 'two_factor_interactions',
    model_version: 8,
    model_factor_ids: [Temperature, IPTG],
    interaction_factor_ids: [Temperature, IPTG],
    confidence_level: 0.95,
    analysis_plan_revision: 2,
    spec_version: 3,
    spec_version_id: ids.specVersion,
    spec_digest: 'd'.repeat(64),
    convention_version: 1,
  },
  blocks_differ: null,
  limit: null,
  reason: null,
} satisfies EffectsPrediction;

function entry(revision: string, fields: Partial<Confirmation> = {}): Confirmation {
  return {
    unit_id: `aaaaaaaa-1111-4222-8333-${revision.padStart(12, '0')}`,
    record_revision: revision,
    plan_revision_id: ids.specVersion,
    original: result,
    run_id: null,
    created_at: '2026-12-05T12:00:00Z',
    status: 'awaiting_result',
    reason: null,
    analysis_result_id: null,
    inside: null,
    observed: null,
    meets_original_limit: null,
    ...fields,
  };
}

function serve({
  effects = structuredClone(effectsPayload),
  prediction = result,
  tag = etag,
  posts = vi.fn<() => Response>(),
  saved = [entry('8')],
}: {
  effects?: typeof effectsPayload;
  prediction?: EffectsPrediction;
  tag?: string;
  posts?: () => Response;
  saved?: Confirmation[];
} = {}) {
  const fit = effects.responses[0]?.fit;
  if (fit) {
    fit.factor_coding.Temperature = {
      kind: 'numeric',
      center: setting,
      half_range: '1',
      unit: '°C',
    };
    fit.terms = fit.terms.filter((term) => term.factors.length > 0);
    fit.design_points.forEach((point) => {
      point.block = 'B1';
    });
  }
  effects.responses.forEach((row) => {
    row.choices = [];
  });
  const writes: RequestInit[] = [];
  const versioned = (data: unknown) => jsonResponse(data, { headers: { etag } });
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(async (input, init) => {
      const url = new URL(String(input), window.location.origin);
      if (url.pathname === path) return versioned(effects);
      if (url.pathname === path + '/prediction')
        return jsonResponse(prediction, { headers: { etag: tag } });
      if (url.pathname === path + '/confirmations') {
        if (init?.method === 'POST') {
          writes.push(init);
          return posts();
        }
        const offset = Number(url.searchParams.get('offset'));
        const limit = Number(url.searchParams.get('limit'));
        return versioned({
          offset,
          limit,
          total: saved.length,
          confirmations: saved.slice(offset, offset + limit),
        });
      }
      if (url.pathname === `/api/experiments/${experiment.id}/design-units`) {
        return versioned({
          units: url.searchParams.getAll('unit_ids').map((id, index) => ({
            id,
            position: 25 + index,
            label: 'Trial A',
          })),
        });
      }
      throw new Error('Unexpected request ' + url.pathname);
    })
  );
  return writes;
}

beforeEach(() => {
  access.role = 'scientist';
  access.canWrite = true;
});
afterEach(() => vi.unstubAllGlobals());

async function predict(editable = true) {
  const user = userEvent.setup();
  const { rerender } = await renderWithProviders(
    <StudyEffectsPanel experiment={{ ...experiment, editable }} />,
    { auth: signedInAs }
  );
  const form = within(await screen.findByRole('region', { name: 'Predict at a setting' }));
  await user.selectOptions(form.getByLabelText('Block'), 'B1');
  await user.click(form.getByRole('button', { name: 'Predict' }));
  await form.findByText('Hidden extrapolation.');
  return { user, rerender };
}

async function review() {
  const { user, rerender } = await predict();
  await user.click(screen.getByRole('button', { name: 'Review confirmation run' }));
  await user.type(screen.getByLabelText('Unit position'), '25');
  await user.type(screen.getByLabelText('Unit label (optional)'), 'Trial A');
  return { user, rerender };
}

const averaged: EffectsPrediction = {
  ...result,
  prediction: { ...result.prediction, runs_per_unit: [2, 2] },
};

it('warns before committing one run against a group average', async () => {
  serve({ prediction: averaged });
  await review();
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('95% prediction interval for one group average (2 runs)');
  expect(dialog).toHaveTextContent('This check uses one run. The fit used 2 runs per unit.');
  expect(within(dialog).getByRole('button', { name: 'Create validation unit' })).toBeEnabled();
});

it('keeps the saved unit beside the verdict and leaves older units unknown', async () => {
  const legacy = { ...result, prediction: { ...result.prediction, runs_per_unit: undefined } };
  serve({
    saved: [
      entry('9', { original: averaged, status: 'compared', observed: 9, inside: false }),
      entry('8', { original: legacy, status: 'compared', observed: 6, inside: true }),
      entry('7', { original: averaged, status: 'unavailable', reason: 'no_numeric_result' }),
    ],
  });
  const user = userEvent.setup();
  await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
  await user.click(await screen.findByRole('button', { name: 'Saved predictions' }));
  const dialog = within(await screen.findByRole('dialog'));
  expect(
    await dialog.findByText('This check uses one run. The fit used 2 runs per unit.')
  ).toBeVisible();
  expect(
    dialog.getByText(/original prediction did not record the number of runs per unit/)
  ).toBeVisible();
  await user.click(dialog.getByText(/Experiment revision 8/));
  expect(dialog.getByText('95% prediction interval for one unit · 5.1 to 8.6 g/L')).toBeVisible();
});

it('reviews a single named block and retries the exact locked setting after a lost reply', async () => {
  const receipt = commandReceipt('experiment.confirmation.commit', 'experiment', experiment.id);
  const posts = vi
    .fn<() => Response>()
    .mockImplementationOnce(() => {
      throw new TypeError('Disconnected');
    })
    .mockImplementationOnce(() =>
      jsonResponse({ ...receipt, result: { ...receipt.result, record_revision: '9' } })
    );
  const writes = serve({ posts, tag: `W/"experiment:${experiment.id}:8"`, saved: [entry('9')] });
  const { user } = await review();
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('30.000000000000000001 °C');
  expect(within(dialog).getByText('B1')).toBeVisible();
  expect(dialog).toHaveTextContent('Titer · Predicted 6.8 g/L');
  expect(dialog).toHaveTextContent('95% prediction interval for one run · 5.1 to 8.6 g/L');
  expect(dialog).toHaveTextContent('Model · Two-factor interactions v8 · Plan revision 2');
  expect(dialog).toHaveTextContent('Hidden extrapolation.');
  expect(writes).toHaveLength(0);
  await user.click(screen.getByRole('button', { name: 'Create validation unit' }));
  await screen.findByText(/result could not be confirmed/);
  expect(screen.getByLabelText('Unit position')).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Close and recover later' }));
  await user.click(screen.getByRole('button', { name: 'Recover confirmation run' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  expect(await screen.findByText('Awaiting result')).toBeVisible();
  expect(screen.getByText('No run assigned')).toBeVisible();
  expect(writes).toHaveLength(2);
  const [first, second] = writes;
  expect(JSON.parse(String(first.body))).toEqual({
    response_id: response.response_id,
    setting: [`${Temperature}:30.000000000000000001`, `${IPTG}:0.1`],
    block: 'B1',
    review_digest: 'c'.repeat(64),
    position: 25,
    label: 'Trial A',
  });
  const headers = new Headers(first.headers);
  expect(headers.get('If-Match')).toBe(`"experiment:${experiment.id}:8"`);
  expect(headers.get('Idempotency-Key')).toBeTruthy();
  expect(new Headers(second.headers).get('Idempotency-Key')).toBe(headers.get('Idempotency-Key'));
  expect(second.body).toBe(first.body);
});

it('keeps the same retry key across temporary loss of write access and closing history', async () => {
  const receipt = commandReceipt('experiment.confirmation.commit', 'experiment', experiment.id);
  const posts = vi
    .fn<() => Response>()
    .mockImplementationOnce(() => jsonResponse({}, { status: 502 }))
    .mockImplementationOnce(() => jsonResponse(receipt));
  const writes = serve({ posts });
  const { user, rerender } = await review();
  await user.click(screen.getByRole('button', { name: 'Create validation unit' }));
  await screen.findByRole('button', { name: 'Retry saved request' });
  access.canWrite = false;
  rerender(<StudyEffectsPanel experiment={experiment} />);
  await screen.findByText('Awaiting result');
  await user.keyboard('{Escape}');
  expect(writes).toHaveLength(1);
  access.canWrite = true;
  rerender(<StudyEffectsPanel experiment={experiment} />);
  await user.click(screen.getByRole('button', { name: 'Recover confirmation run' }));
  await user.click(screen.getByRole('button', { name: 'Retry saved request' }));
  await waitFor(() => expect(writes).toHaveLength(2));
  expect(writes[1].body).toBe(writes[0].body);
  const keys = writes.map((request) => new Headers(request.headers).get('Idempotency-Key'));
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).toBe(keys[0]);
});

it('opens history without another write if the save reply was lost before edits closed', async () => {
  const writes = serve({
    posts: () => {
      throw new TypeError('Disconnected');
    },
  });
  const { user, rerender } = await review();
  await user.click(screen.getByRole('button', { name: 'Create validation unit' }));
  await screen.findByRole('button', { name: 'Retry saved request' });
  rerender(<StudyEffectsPanel experiment={{ ...experiment, editable: false }} />);
  expect(await screen.findByText('Awaiting result')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent(/save could not be confirmed/i);
  await user.keyboard('{Escape}');
  await user.click(await screen.findByRole('button', { name: 'Saved predictions' }));
  expect(await screen.findByText('Awaiting result')).toBeVisible();
  expect(writes).toHaveLength(1);
});

it('returns focus after canceling and drops the offer when a factor changes', async () => {
  const writes = serve();
  const { user } = await review();
  await user.keyboard('{Escape}');
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Review confirmation run' })).toHaveFocus()
  );
  await user.selectOptions(screen.getByLabelText('IPTG'), '0.5');
  expect(screen.queryByRole('button', { name: 'Review confirmation run' })).toBeNull();
  expect(writes).toHaveLength(0);
});

it.each(['viewer', 'no capability', 'read only', 'no review', 'missing tag'])(
  'does not offer a write with %s',
  async (reason) => {
    access.role = reason === 'viewer' ? 'viewer' : 'scientist';
    access.canWrite = reason !== 'no capability';
    serve({
      prediction: reason === 'no review' ? { ...result, confirmation: null } : result,
      tag: reason === 'missing tag' ? '' : etag,
    });
    await predict(reason !== 'read only');
    expect(screen.queryByRole('button', { name: 'Review confirmation run' })).toBeNull();
  }
);

it.each([
  ['execution_block_required', 'Choose an execution block.'],
  ['factor_units_differ', 'Current factor units differ from the fitted design.'],
  ['unsupported_precision', 'Use at most 38 digits and 18 decimal places per factor value.'],
  ['undeclared_level', 'A factor level is no longer declared.'],
] as const)('keeps the estimate when %s prevents confirmation', async (reason, message) => {
  serve({
    prediction: {
      ...result,
      prediction:
        reason === 'execution_block_required'
          ? { ...result.prediction, block: null, runs: null, prediction: null, one_sided: null }
          : result.prediction,
      confirmation: null,
      confirmation_reason: reason,
    },
  });
  await predict();
  expect(screen.getByText('Estimate 6.8 g/L')).toBeVisible();
  expect(screen.getByText(`Confirmation unavailable · ${message}`)).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Review confirmation run' })).toBeNull();
});

it.each([
  [412, 'precondition_failed'],
  [409, 'inputs_changed'],
  [409, 'confirmation_unavailable'],
  [409, 'idempotency_key_mismatch'],
] as const)('discards the review after %s %s', async (status, code) => {
  const writes = serve({ posts: () => jsonResponse({ detail: { code } }, { status }) });
  const { user } = await review();
  await user.click(screen.getByRole('button', { name: 'Create validation unit' }));
  await user.click(await screen.findByRole('button', { name: 'Close and predict again' }));
  expect(screen.queryByRole('button', { name: 'Review confirmation run' })).toBeNull();
  expect(writes).toHaveLength(1);
});

it('withdraws the review and saved checks after access loss', async () => {
  serve({ posts: () => jsonResponse({ detail: { code: 'not_found' } }, { status: 404 }) });
  const { user } = await review();
  await user.click(screen.getByRole('button', { name: 'Create validation unit' }));
  expect(await screen.findByText(/check your current workspace access/)).toBeVisible();
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Saved predictions' })).toBeNull();
});

it('keeps original predictions separate for the same setting when the current model changes', async () => {
  const original: EffectsPrediction = {
    ...result,
    confirmation: {
      ...result.confirmation,
      model: 'main_effects',
      analysis_plan_revision: 1,
      interaction_factor_ids: [],
    },
    prediction: { ...result.prediction, estimate: 1, prediction: [0, 2] },
  };
  serve({
    saved: [
      entry('9'),
      entry('8', { original, status: 'compared', observed: 0, inside: true, run_id: ids.run }),
    ],
  });
  const user = userEvent.setup();
  await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'Saved predictions' }));
  await user.click(await screen.findByText(/Experiment revision 8/));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('Awaiting result')).toBeVisible();
  expect(dialog.getByText('Current observation 0 g/L · Inside original interval')).toBeVisible();
  expect(dialog.queryByText(/original limit/i)).toBeNull();
  expect(dialog.getByText(/Original model · Main effects v8 · Plan revision 1/)).toBeVisible();
  expect(dialog.getByText('95% prediction interval for one run · 0 to 2 g/L')).toBeVisible();
  expect(dialog.getByRole('link', { name: 'View assigned run' })).toHaveAttribute(
    'href',
    `/runs/${ids.run}`
  );
  await user.click(dialog.getByText(/Experiment revision 9/));
  expect(
    dialog.getByText(/Original model · Two-factor interactions v8 · Plan revision 2/)
  ).toBeVisible();
  expect(dialog.getAllByText(/Current model · Two-factor interactions v8/)).toHaveLength(2);
});

it.each([
  [26.468657, 27, '26.47', '27', '26.28', '33.29', '27.41', '32.16'],
  [26.999, 27, '26.999', '27', '26.28', '33.29', '27.41', '32.16'],
  [27, 27.001, '27', '27.001', '26.28', '33.29', '27.41', '32.16'],
  [26.28, 27, '26.28', '27', '26.2799', '33.2854', '27.4055', '32.1597'],
  [26.9, 27.40551, '26.9', '27.40551', '26.28', '33.29', '27.41', '32.16'],
] as const)(
  'shows observation %s inside the original interval but below %s',
  async (value, lower, observedText, minimumText, intervalStart, intervalEnd, forecastLower, forecastUpper) => {
    const original: EffectsPrediction = {
      ...result,
      prediction: {
        ...result.prediction,
        estimate: 29.782632,
        support: {
          status: 'untested',
          message: 'Untested setting.',
          leverage: 0.1,
          max_leverage: 0.5,
        },
        prediction: [26.279912, 33.285352],
        one_sided: [27.405519, 32.159745],
      },
      limit: { lower, upper: null, verdict: 'pass', bounds: [27.405519, 32.159745] },
    };
    serve({
      saved: [
        entry('8', {
          original,
          status: 'compared',
          run_id: ids.run,
          observed: value,
          inside: true,
          meets_original_limit: false,
        }),
      ],
    });
    const user = userEvent.setup();
    await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
    await user.click(screen.getByRole('button', { name: 'Saved predictions' }));
    const dialog = within(screen.getByRole('dialog'));
    expect(
      await dialog.findByText(`Current observation ${observedText} g/L · Inside original interval`)
    ).toBeVisible();
    await user.click(
      dialog.getByText(`Observation did not meet original limit (≥ ${minimumText} g/L)`)
    );
    expect(
      dialog.getByText(
        `Original forecast · Pass · > ${minimumText} g/L · 95% lower bound ${forecastLower} g/L · 95% upper bound ${forecastUpper} g/L`
      )
    ).toBeVisible();
    expect(
      dialog.getByText(
        `95% prediction interval for one run · ${intervalStart} to ${intervalEnd} g/L`
      )
    ).toBeVisible();
  }
);

const close = {
  ...result,
  prediction: {
    ...result.prediction,
    estimate: 10.0004,
    confidence: [10.0002, 10.0006],
    prediction: [10.0001, 10.0007],
    one_sided: [10.00016, 10.00064],
  },
  limit: { lower: null, upper: 11, verdict: 'pass', bounds: [10.00016, 10.00064] },
} satisfies EffectsPrediction;

it('reviews a prediction whose interval four figures would collapse', async () => {
  serve({ prediction: close });
  await review();
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('Titer · Predicted 10.0004 g/L');
  expect(dialog).toHaveTextContent('10.0001 to 10.0007 g/L');
});

it('prints a saved estimate and observation in order with every bound beside them', async () => {
  serve({
    saved: [
      entry('8', {
        original: close,
        status: 'compared',
        run_id: ids.run,
        analysis_result_id: ids.analysisResult,
        observed: 10.00018,
        inside: true,
        meets_original_limit: true,
      }),
    ],
  });
  await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
  await userEvent.click(screen.getByRole('button', { name: 'Saved predictions' }));
  await userEvent.click(
    await screen.findByText('Current observation 10.00018 g/L · Inside original interval')
  );
  const dialog = screen.getByRole('dialog');
  expect(dialog).toHaveTextContent('Original prediction 10.0004 g/L');
  expect(dialog).toHaveTextContent('10.0001 to 10.0007 g/L');
  expect(dialog).toHaveTextContent('lower bound 10.00016 g/L · 95% upper bound 10.00064 g/L');
});

it('refreshes the current result and verdict while keeping the original prediction', async () => {
  const saved = [
    entry('8', {
      original: {
        ...result,
        inputs_digest: 'b'.repeat(64),
        limit: { lower: 7, upper: 8, verdict: 'unknown', bounds: [5.1, 8.6] },
      },
      status: 'compared',
      run_id: ids.run,
      analysis_result_id: ids.analysisResult,
      observed: 7,
      inside: true,
      meets_original_limit: true,
    }),
  ];
  serve({ saved });
  const user = userEvent.setup();
  await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
  await user.click(screen.getByRole('button', { name: 'Saved predictions' }));
  await user.click(await screen.findByText('Current observation 7 g/L · Inside original interval'));
  const dialog = within(screen.getByRole('dialog'));
  expect(dialog.getByText('Observation met original limits (7 to 8 g/L)')).toBeVisible();
  expect(
    dialog.getByText('Original forecast · Outside model support · Limits 7 to 8 g/L')
  ).toBeVisible();
  expect(
    dialog.getByText('Current model · Two-factor interactions v8 · Plan revision 2')
  ).toBeVisible();
  expect(dialog.getByText(`Current result ID · ${ids.analysisResult}`)).toBeVisible();
  saved[0] = {
    ...saved[0],
    analysis_result_id: '87888889-1111-4222-8333-444444444444',
    observed: 9,
    inside: false,
    meets_original_limit: false,
  };
  await user.click(dialog.getByRole('button', { name: 'Refresh' }));
  expect(
    await dialog.findByText('Current observation 9 g/L · Outside original interval')
  ).toBeVisible();
  expect(dialog.getByText('Observation did not meet original limits (7 to 8 g/L)')).toBeVisible();
  expect(
    dialog.getByText('Current result ID · 87888889-1111-4222-8333-444444444444')
  ).toBeVisible();
  expect(dialog.getByText('Original prediction 6.8 g/L')).toBeVisible();
  expect(dialog.getByText('95% prediction interval for one run · 5.1 to 8.6 g/L')).toBeVisible();

  saved[0] = {
    ...saved[0],
    status: 'unavailable',
    reason: 'result_not_current',
    analysis_result_id: null,
    observed: null,
    inside: null,
    meets_original_limit: null,
  };
  await user.click(dialog.getByRole('button', { name: 'Refresh' }));
  expect(await dialog.findByText('Unavailable · Result is out of date')).toBeVisible();
  expect(dialog.queryByText(/original limit/i)).toBeNull();
});

it('pages through the saved checks as a viewer without an active response', async () => {
  access.role = 'viewer';
  const effects = structuredClone(effectsPayload);
  effects.responses = [];
  serve({
    effects,
    saved: [
      entry('14', { status: 'compared', run_id: ids.run, observed: 9, inside: false }),
      entry('13', { status: 'unavailable', reason: 'setting_changed' }),
      entry('12', { status: 'unavailable', reason: 'no_numeric_result' }),
      entry('11', { status: 'unavailable', reason: 'response_changed' }),
      entry('10', { status: 'unavailable', reason: 'result_not_current' }),
      entry('9', { status: 'unavailable', reason: 'binding_closed' }),
      entry('8', { status: 'unavailable', reason: 'response_retired' }),
      entry('7', { status: 'unavailable', reason: 'censored_result' }),
    ],
  });
  const user = userEvent.setup();
  await renderWithProviders(<StudyEffectsPanel experiment={experiment} />, { auth: signedInAs });
  await screen.findByText('No active response.');
  await user.click(screen.getByRole('button', { name: 'Saved predictions' }));
  expect(
    await screen.findByText('Current observation 9 g/L · Outside original interval')
  ).toBeVisible();
  expect(screen.getByText(/settings differ/)).toBeVisible();
  expect(screen.getByText('Unavailable · No numeric result')).toBeVisible();
  expect(screen.getByText(/Response definition or unit changed/)).toBeVisible();
  expect(screen.getByText(/Result is out of date/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Next' }));
  expect(await screen.findByText(/permanently closed/)).toBeVisible();
  expect(screen.getByText('Unavailable · Response retired')).toBeVisible();
  expect(
    screen.getByText('Unavailable · Unresolved censoring at the reporting limit')
  ).toBeVisible();
  await user.click(screen.getByText(/Experiment revision 9/));
  expect(screen.getAllByText('Current fit unavailable')[0]).toBeVisible();
});
