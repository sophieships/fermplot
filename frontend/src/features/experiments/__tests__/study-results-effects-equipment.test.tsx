import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { testQueryWrapper } from '@/__tests__/query-client';
import type {
  EffectsEquipmentRead,
  EffectsFit,
  EquipmentPoint,
} from '@/lib/api/endpoints/study-results';
import { EffectsPredict } from '../components/results-effects-predict';

afterEach(() => vi.unstubAllGlobals());

const target = effectsPayload.responses[0].response_id;
const limited = effectsPayload.responses[1].response_id;
const identity = { response_id: target, inputs_digest: 'c'.repeat(64), execution_block: 'B2' };
const center: EquipmentPoint = {
  natural: { Temperature: '36.5', IPTG: '0.4' },
  coded: { Temperature: 0.857, IPTG: 0.5 },
  status: 'pass',
  estimate: 6.8,
  reason: null,
  response_id: null,
};
const point = {
  center,
  tolerance: {
    status: 'violation',
    splits: 0,
    counterexample: {
      ...center,
      natural: { Temperature: '36.75', IPTG: '0.4' },
      reason: 'limit_not_passed',
      response_id: limited,
      status: 'violation',
    },
  },
} as const;

function answer(result: EffectsEquipmentRead['result']) {
  return Response.json({
    ...identity,
    limited_responses: { [limited]: 'Acetate' },
    limit_runs_per_unit: { [limited]: [6, 6] },
    result,
  });
}

function setup(candidates: EffectsFit['candidates'] = [], blocked = true) {
  const effects = structuredClone(effectsPayload);
  const [response] = effects.responses;
  effects.responses = [response];
  effects.equipment = {
    [target]: {
      inputs_digest: identity.inputs_digest,
      objective: 'maximize',
      block_required: blocked,
    },
  };
  const fit = response.fit!;
  fit.model = 'full_quadratic';
  if (!blocked) {
    fit.terms = fit.terms.filter((term) => term.factors.length > 0);
    fit.design_points = fit.design_points.map((point) => ({ ...point, block: 'B1' }));
  }
  fit.candidates = candidates;
  fit.factor_coding = {
    Temperature: { kind: 'numeric', center: '33.5', half_range: '3.5', unit: '°C' },
    IPTG: { kind: 'numeric', center: '0.3', half_range: '0.2', unit: 'mM' },
  };
  const fetchMock = vi.fn<typeof fetch>();
  vi.stubGlobal('fetch', fetchMock);
  render(<EffectsPredict effects={effects} response={response} fit={fit} />, {
    wrapper: testQueryWrapper(),
  });
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  const user = userEvent.setup();
  const choose = (name: string) => user.click(form.getByRole('button', { name }));
  const edit = async (name: RegExp, value: string) => {
    const input = form.getByRole('spinbutton', { name });
    await user.clear(input);
    await user.type(input, value);
  };
  const select = (block: string) =>
    user.selectOptions(form.getByRole('combobox', { name: 'Block' }), block);
  return { form, choose, edit, select, fetchMock, user };
}

it('keeps a single named batch out of an unblocked tolerance check', async () => {
  const { form, choose, fetchMock } = setup([], false);
  fetchMock.mockResolvedValueOnce(
    Response.json({
      ...identity,
      execution_block: null,
      limited_responses: {},
      result: { center, tolerance: { status: 'pass', splits: 0, counterexample: null } },
    })
  );
  await choose('Tolerance');
  await choose('Check tolerance');
  expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body)).execution_block).toBeNull();
  expect(form.queryByRole('combobox', { name: 'Block' })).toBeNull();
  expect(await form.findByRole('status')).toHaveTextContent('Full tolerance passed');
});

it('submits one block and exact physical decimals, identifies the limiting witness and clears it on edits', async () => {
  const { form, choose, edit, select, fetchMock } = setup();
  fetchMock.mockResolvedValueOnce(answer(point));
  await choose('Tolerance');
  await choose('Check tolerance');
  expect(fetchMock).not.toHaveBeenCalled();
  await select('B2');
  await edit(/Temperature \(°C\)/, '36.5');
  await edit(/IPTG \(mM\)/, '0.4');
  await edit(/Temperature tolerance/, '0.250000000000000001');
  await choose('Check tolerance');
  const result = await form.findByRole('status');
  expect(result).toHaveTextContent('Titer · Block B2');
  expect(result).toHaveTextContent('Acetate · Limits for one new group average (6 runs)');
  expect(result).toHaveTextContent('Setting passed · Temperature 36.5 °C · IPTG 0.4 mM');
  expect(result).toHaveTextContent(
    'Full tolerance did not pass · Acetate · Prediction for one new group average (6 runs) did not pass the limit at Temperature 36.75 °C'
  );
  const [url, init] = fetchMock.mock.calls[0];
  expect(String(url)).toContain('/effects/equipment');
  const { Temperature, IPTG } = effectsPayload.factor_ids;
  expect(JSON.parse(String(init?.body))).toEqual({
    ...identity,
    setting: {
      [Temperature]: { value: '36.5', half_width: '0.250000000000000001' },
      [IPTG]: { value: '0.4', half_width: '0' },
    },
  });
  await edit(/Temperature tolerance/, '0.1');
  expect(form.queryByRole('status')).toBeNull();
});

it('switches from equipment increments to tolerance with the exact candidate, block and entered widths', async () => {
  const natural = { Temperature: '36.4999999999999999985', IPTG: '0.4' };
  const { form, choose, edit, select, fetchMock, user } = setup([
    {
      natural,
      coded: center.coded,
      prediction: {
        block: 'B2',
        estimate: 6.8,
        confidence: [6.4, 7.3],
        prediction: [5.1, 8.6],
        one_sided: [5.5, 8.2],
        support: { status: 'untested', leverage: 0.4, max_leverage: 0.6 },
        runs: 1,
      },
      limits: [],
      on_box_face: false,
      on_leverage_boundary: false,
    },
  ]);
  fetchMock.mockResolvedValueOnce(answer({ ...point, center: { ...center, natural } }));
  await choose('Equipment increments');
  await select('B1');
  await edit(/Temperature tolerance/, '0.25');
  await edit(/IPTG tolerance/, '0.01');
  await user.click(screen.getByRole('button', { name: 'Check settings' }));
  expect(form.getByRole('button', { name: 'Tolerance', pressed: true })).toBeVisible();
  await choose('Check tolerance');
  await form.findByRole('status');
  const { Temperature, IPTG } = effectsPayload.factor_ids;
  expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
    ...identity,
    setting: {
      [Temperature]: { value: '36.4999999999999999985', half_width: '0.25' },
      [IPTG]: { value: '0.4', half_width: '0.01' },
    },
  });
});

it('identifies a tolerance check with no response limits as a check of model support', async () => {
  const { form, choose, select, fetchMock } = setup();
  fetchMock.mockResolvedValueOnce(
    Response.json({
      ...identity,
      limited_responses: {},
      result: { center, tolerance: { status: 'pass', counterexample: null, splits: 0 } },
    })
  );
  await choose('Tolerance');
  await select('B2');
  await choose('Check tolerance');
  const result = await form.findByRole('status');
  expect(result).toHaveTextContent('Model support only · No response limits');
  expect(result).toHaveTextContent('Full tolerance passed');
});

it('distinguishes the best supported setting from the best one passing full tolerance', async () => {
  const { form, choose, edit, select, fetchMock } = setup();
  const grid = {
    total_points: '75',
    evaluated_points: 75,
    feasible_points: 67,
    checked_boxes: 3,
    pointwise_status: 'optimal',
    robust_status: 'optimal',
    rejected_example: null,
    pointwise: point,
    robust: { ...center, natural: { Temperature: '36', IPTG: '0.4' }, estimate: 6.6 },
    robust_bound: 6.6,
  } as const;
  fetchMock.mockResolvedValueOnce(answer(grid)).mockResolvedValueOnce(
    answer({
      ...grid,
      total_points: '5000',
      evaluated_points: 4096,
      pointwise_status: 'budget_exhausted',
      robust_status: 'budget_exhausted',
      robust_bound: null,
    })
  );
  await choose('Equipment increments');
  await select('B2');
  await edit(/Temperature increment/, '0.5');
  await edit(/IPTG increment/, '0.1');
  await edit(/Temperature tolerance/, '0.25');
  await choose('Search settings');
  const result = await form.findByRole('status');
  expect(result).toHaveTextContent('Best supported setting · Temperature 36.5 °C');
  expect(result).toHaveTextContent('Pointwise coverage applies to prespecified settings.');
  expect(result).toHaveTextContent('Confirm search winners independently.');
  expect(result).toHaveTextContent('Best setting passing full tolerance · Temperature 36 °C');
  expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
    ...identity,
    axes: {
      [effectsPayload.factor_ids.Temperature]: {
        low: '30',
        high: '37',
        step: '0.5',
        half_width: '0.25',
      },
      [effectsPayload.factor_ids.IPTG]: { low: '0.1', high: '0.5', step: '0.1', half_width: '0' },
    },
  });
  await edit(/Temperature increment/, '0.001');
  expect(form.queryByRole('status')).toBeNull();
  await choose('Search settings');
  const partial = await form.findByRole('status');
  expect(partial).toHaveTextContent('4096 of 5000 settings checked');
  expect(partial).toHaveTextContent('Results are provisional');
  expect(partial).toHaveTextContent('Provisional setting passing full tolerance');
  expect(partial).not.toHaveTextContent(/best|infeasible|optimal/i);
  await select('B1');
  expect(form.queryByRole('status')).toBeNull();
});

it('withholds an unresolved tolerance and discards a late answer after an edit', async () => {
  const { form, choose, edit, select, fetchMock } = setup();
  const pending = Promise.withResolvers<Response>();
  fetchMock
    .mockResolvedValueOnce(
      answer({
        center,
        tolerance: { status: 'budget_exhausted', counterexample: null, splits: 128 },
      })
    )
    .mockReturnValueOnce(pending.promise);
  await choose('Tolerance');
  await select('B2');
  await edit(/Temperature tolerance/, '0.25');
  await choose('Check tolerance');
  expect(await form.findByRole('status')).toHaveTextContent('Full tolerance unresolved');
  await choose('Check tolerance');
  await form.findByRole('button', { name: 'Checking…' });
  await edit(/IPTG tolerance/, '0.01');
  await act(async () => pending.resolve(answer(point)));
  expect(form.queryByRole('status')).toBeNull();
});
