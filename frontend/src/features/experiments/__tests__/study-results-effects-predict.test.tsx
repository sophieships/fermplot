import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { testQueryWrapper } from '@/__tests__/query-client';
import { EffectsPredict } from '../components/results-effects-predict';

afterEach(() => vi.unstubAllGlobals());

it('submits natural settings and separates mean confidence from a one-run prediction', async () => {
  const { experiment_id: experimentId, factor_ids: factorIds, responses } = effectsPayload;
  const [response] = responses;
  const fetchMock = vi.fn<typeof fetch>(async () =>
    Response.json({
      response_id: response.response_id,
      inputs_digest: response.inputs_digest,
      reason: null,
      prediction: {
        coded: { Temperature: 0, IPTG: '0.5' },
        natural: { Temperature: '32', IPTG: '0.5' },
        estimate: 6.8,
        confidence: [6.4, 7.3],
        prediction: [5.1, 8.6],
        one_sided: [5.5, 8.2],
        block: 'Average of blocks',
        runs: 1,
        support: {
          status: 'untested',
          message: 'Within tested ranges. Combination untested.',
          leverage: 0.08,
          max_leverage: 0.58,
        },
      },
      limit: { lower: null, upper: 8.3, verdict: 'pass', bounds: [5.5, 8.2] },
      blocks_differ: null,
    })
  );
  vi.stubGlobal('fetch', fetchMock);
  const fit = structuredClone(response.fit!);
  fit.factor_coding.Temperature = { kind: 'numeric', center: '31', half_range: '1', unit: '°C' };
  render(
    <EffectsPredict
      experimentId={experimentId}
      factorIds={factorIds}
      response={response}
      fit={fit}
    />,
    {
      wrapper: testQueryWrapper(),
    }
  );

  const user = userEvent.setup();
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  const temperature = form.getByRole('spinbutton', { name: 'Temperature (°C)' });
  await user.clear(temperature);
  await user.type(temperature, '32');
  await user.selectOptions(form.getByRole('combobox', { name: 'IPTG' }), '0.5');
  expect(form.getByRole('combobox', { name: 'Block' })).toHaveDisplayValue('Average of blocks');
  await user.click(form.getByRole('button', { name: 'Predict' }));

  expect(await form.findByText('Within tested ranges. Combination untested.')).toBeVisible();
  expect(form.getByText('95% confidence interval for the mean · 6.4 to 7.3 g/L')).toBeVisible();
  expect(form.getByText('95% prediction interval for one new run · 5.1 to 8.6 g/L')).toBeVisible();
  expect(form.getByText(/Pass.*each limit at 95% for one new run/)).toBeVisible();
  const url = new URL(String(fetchMock.mock.calls[0][0]), window.location.origin);
  expect(url.pathname).toBe(`/api/experiments/${experimentId}/effects/prediction`);
  expect(url.searchParams.get('response_id')).toBe(response.response_id);
  expect(url.searchParams.getAll('setting')).toEqual([
    `${factorIds.Temperature}:32`,
    `${factorIds.IPTG}:0.5`,
  ]);
  expect(url.searchParams.has('block')).toBe(false);
});

it('keeps focus on Predict while the prediction is pending', async () => {
  const { experiment_id: experimentId, factor_ids: factorIds, responses } = effectsPayload;
  const [response] = responses;
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>(() => new Promise<Response>(() => {}))
  );
  render(
    <EffectsPredict
      experimentId={experimentId}
      factorIds={factorIds}
      response={response}
      fit={response.fit!}
    />,
    { wrapper: testQueryWrapper() }
  );

  const user = userEvent.setup();
  const form = within(screen.getByRole('region', { name: 'Predict at a setting' }));
  await user.click(form.getByRole('button', { name: 'Predict' }));

  const pending = await form.findByRole('button', { name: 'Predicting…' });
  expect(pending).toHaveFocus();
  expect(pending).toHaveAttribute('aria-disabled', 'true');
});
