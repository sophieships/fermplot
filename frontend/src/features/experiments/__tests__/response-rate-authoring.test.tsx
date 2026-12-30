import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  listedMetricFixture,
  responseAuthoring,
  selectedMetricFixture,
} from '@/__tests__/fixtures/response';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { components } from '@/lib/api/generated/openapi';
import { ResponseSpecFields } from '../components/response-spec-fields';
import { buildSpec, type SpecDraft, specDraft } from '../lib/response-spec-drafts';
import { glucose } from './balance-response-fixtures';
import { openResponses } from './response-editor-harness';
import { ids } from './study-results-fixtures';

type SelectedMetric = components['schemas']['SelectedMetric'];

const selectedMetric = selectedMetricFixture({ id: ids.metric, is_active: false });

let api: ApiFetchStub;
function serveSelected(...metrics: SelectedMetric[]) {
  api.on('get', '/api/metric-types/selected', { metrics, catalogue_epoch: '9' });
}

beforeEach(() => {
  api = stubApiFetch();
  serveSelected(selectedMetric);
  api.on('get', '/api/metrics', { metrics: [], total: 51, limit: 50, offset: 0 });
  api.on('get', '/api/event-kinds', []);
});

const basisId = '11111111-1111-4222-8333-444444444444';
const outputId = '22222222-1111-4222-8333-444444444444';
const inverseId = '33333333-1111-4222-8333-444444444444';
const rateChoices = [
  {
    approval: {
      fit: 'linear' as const,
      input_basis: { unit_id: basisId, dimensionless: false },
      output_unit_id: outputId,
      rationale: 'Reviewed rate.',
    },
    relation: { output_unit_id: outputId, numerator_unit_id: basisId },
  },
  {
    approval: {
      fit: 'log_linear' as const,
      input_basis: { unit_id: basisId, dimensionless: false },
      output_unit_id: inverseId,
      rationale: 'Reviewed ratio scale.',
    },
    relation: { output_unit_id: inverseId, numerator_unit_id: null },
  },
];
function RateFields({
  initial = specDraft(),
  onChange,
}: {
  initial?: SpecDraft;
  onChange?: (draft: SpecDraft) => void;
}) {
  const [value, setValue] = useState({ ...initial, metricId: selectedMetric.id });
  return (
    <ResponseSpecFields
      experimentId={ids.experiment}
      id="rate"
      draft={value}
      toleranceDefaults={responseAuthoring.event_tolerance}
      metrics={[{ ...selectedMetric, rate_choices: rateChoices }]}
      units={[
        {
          id: basisId,
          name: 'grams per litre',
          symbol: 'g/L',
          unit_type: 'concentration',
          base_unit_id: null,
        },
        {
          id: outputId,
          name: 'grams per litre per hour',
          symbol: 'g/L/h',
          unit_type: 'rate',
          base_unit_id: null,
        },
        {
          id: inverseId,
          name: 'inverse hours',
          symbol: 'h⁻¹',
          unit_type: 'rate',
          base_unit_id: null,
        },
      ]}
      disabled={false}
      onChange={(draft) => {
        setValue(draft);
        onChange?.(draft);
      }}
    />
  );
}

it('authors a window with separate start and end event kinds', async () => {
  api.on('get', '/api/event-kinds', [
    { code: 'inoculation', label: 'Inoculation', position: 1, aliases: [], retired_at: null },
    { code: 'feed_start', label: 'Feed start', position: 2, aliases: [], retired_at: null },
  ]);
  const user = userEvent.setup();
  const onChange = vi.fn<(draft: SpecDraft) => void>();
  await renderWithProviders(
    <RateFields initial={{ ...specDraft(), outputChoice: basisId }} onChange={onChange} />
  );
  await user.selectOptions(screen.getByLabelText('Window'), 'Between events');
  const start = screen.getByLabelText('Start event kind');
  const end = screen.getByLabelText('End event kind');
  await waitFor(() => expect(start).toBeEnabled());
  await user.selectOptions(start, 'Inoculation');
  await user.selectOptions(end, 'Feed start');
  expect(start).toHaveValue('inoculation');
  expect(end).toHaveValue('feed_start');
  expect(buildSpec(onChange.mock.lastCall![0])).toMatchObject({
    ok: true,
    spec: {
      selection: {
        window: {
          kind: 'event_span',
          start: { policy: 'unique_event_kind:v1', event_kind: 'inoculation' },
          end: { policy: 'unique_event_kind:v1', event_kind: 'feed_start' },
        },
      },
    },
  });
});

describe('Reviewed rate authoring', () => {
  it('keeps an unknown fit selected until the user chooses a supported fit', async () => {
    serveSelected({
      ...selectedMetric,
      rate_choices: [
        {
          ...rateChoices[0],
          approval: {
            ...rateChoices[0].approval,
            fit: 'robust' as (typeof rateChoices)[number]['approval']['fit'],
          },
        },
        ...rateChoices,
      ],
    });
    const user = userEvent.setup();
    await renderWithProviders(<RateFields />);
    await screen.findByRole('option', { name: 'Rate' });
    await user.selectOptions(screen.getByLabelText('Calculation'), 'rate:v1');
    const fit = screen.getByLabelText('Rate fit');
    expect(fit).toHaveValue('robust');
    expect(screen.getByRole('option', { name: 'Unknown fit', selected: true })).toBeVisible();
    await user.selectOptions(fit, 'linear');
    expect(screen.getByRole('option', { name: 'Linear', selected: true })).toBeVisible();
  });

  it('uses only selected-metric approvals and resets invalid method, basis and output transitions', async () => {
    serveSelected({ ...selectedMetric, rate_choices: rateChoices });
    const user = userEvent.setup();
    await renderWithProviders(<RateFields />);
    await screen.findByRole('option', { name: 'Rate' });
    await user.selectOptions(screen.getByLabelText('Calculation'), 'rate:v1');
    await user.selectOptions(screen.getByLabelText('Input basis'), basisId);
    expect(screen.getByLabelText('Output unit')).not.toHaveTextContent('Dimensionless');
    expect(screen.getByLabelText('Output unit')).not.toHaveTextContent('h⁻¹');
    await user.selectOptions(screen.getByLabelText('Output unit'), outputId);
    await user.selectOptions(screen.getByLabelText('Rate fit'), 'log_linear');
    expect(screen.getByLabelText('Input basis')).toHaveValue('');
    expect(screen.getByLabelText('Output unit')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Input basis'), basisId);
    await user.selectOptions(screen.getByLabelText('Output unit'), inverseId);
    await user.selectOptions(screen.getByLabelText('Calculation'), 'event_value:v1');
    expect(screen.getByLabelText('Window')).toHaveValue('event');
    expect(screen.getByLabelText('Output unit')).toHaveValue('');
    await user.selectOptions(screen.getByLabelText('Calculation'), 'rate:v1');
    expect(screen.getByLabelText('Window')).toHaveValue('all');
    expect(screen.getByLabelText('Input basis')).toHaveValue('');
  });

  it('offers only catalog units as the output of a non-rate method', async () => {
    await renderWithProviders(<RateFields />);
    await waitFor(() => expect(screen.getByLabelText('Metric')).toHaveTextContent(/Titer/));
    const output = screen.getByLabelText('Output unit');
    expect(within(output).queryByRole('option', { name: 'Dimensionless' })).toBeNull();
    expect(within(output).getByRole('option', { name: 'g/L — grams per litre' })).toBeVisible();
  });

  it('does not authorize rate from fallback metadata and preserves unavailable saved choices', async () => {
    const view = await renderWithProviders(<RateFields />);
    await waitFor(() => expect(screen.getByLabelText('Metric')).toHaveTextContent(/Titer/));
    expect(screen.queryByRole('option', { name: 'Rate' })).not.toBeInTheDocument();
    view.unmount();
    await renderWithProviders(
      <RateFields
        initial={{
          ...specDraft(),
          method: 'rate:v1',
          rateFit: 'log_linear',
          inputBasisChoice: basisId,
          outputChoice: inverseId,
        }}
      />
    );
    expect(await screen.findByText(/No current reviewed rate choices/)).toBeVisible();
    expect(screen.getByLabelText('Input basis')).toHaveValue(basisId);
    expect(screen.getByLabelText('Input basis')).toBeDisabled();
    expect(screen.getByLabelText('Output unit')).toHaveValue(inverseId);
  });
});

describe('Response metric discovery', () => {
  it('keeps an inactive UUID label while browsing server pages and searching beyond the first page', async () => {
    const user = userEvent.setup();
    await renderWithProviders(<RateFields />);
    await waitFor(() =>
      expect(screen.getByLabelText('Metric')).toHaveTextContent('Titer (titer) · Inactive')
    );
    expect(api.lastRequest('get', '/api/metric-types/selected').query.getAll('ids')).toEqual([
      selectedMetric.id,
    ]);
    const lastSearch = () => Object.fromEntries(api.lastRequest('get', '/api/metrics').query);
    await user.click(screen.getByLabelText('Metric'));
    await user.click(await screen.findByRole('button', { name: 'Next' }));
    await waitFor(() => expect(lastSearch()).toMatchObject({ offset: '50', limit: '50' }));
    await user.type(screen.getByLabelText('Search metrics'), 'ethanol');
    await waitFor(() =>
      expect(lastSearch()).toMatchObject({
        search: 'ethanol',
        offset: '0',
        include_unreviewed: 'true',
      })
    );
    await user.keyboard('{Escape}');
    expect(screen.getByLabelText('Metric')).toHaveTextContent('Titer (titer) · Inactive');
  });
});

it('aborts a metric search that a newer search supersedes', async () => {
  const user = userEvent.setup();
  await renderWithProviders(<RateFields />);
  await screen.findByText('Titer (titer) · Inactive');
  await user.click(screen.getByLabelText('Metric'));
  await screen.findByRole('button', { name: 'Next' });
  api.on('get', '/api/metrics', () => new Promise<never>(() => {}));
  const search = (text: string) =>
    api.requestsTo('get', '/api/metrics').find(({ query }) => query.get('search') === text);
  await user.type(screen.getByLabelText('Search metrics'), 'eth');
  await waitFor(() => expect(search('eth')?.signal?.aborted).toBe(false));
  await user.type(screen.getByLabelText('Search metrics'), 'anol');
  await waitFor(() => expect(search('ethanol')?.signal?.aborted).toBe(false));
  expect(search('eth')?.signal?.aborted).toBe(true);
});

it('lets a custom event response replace the served default tolerance', async () => {
  const user = userEvent.setup();
  await renderWithProviders(<RateFields />);
  await screen.findByText('Titer (titer) · Inactive');
  await user.selectOptions(screen.getByLabelText('Calculation'), 'event_value:v1');
  const tolerance = screen.getByLabelText('Tolerance (hours, inclusive) · Default');
  expect(tolerance).toHaveValue('0.5');
  await user.clear(tolerance);
  await user.type(tolerance, '3');
  expect(screen.getByLabelText('Tolerance (hours, inclusive)')).toHaveValue('3');
});

it('requests eligible metrics and authors a harvest titer with source-specific tolerance', async () => {
  const metric = {
    ...glucose,
    code: 'titer',
    display_name: 'Titer',
    species: 'product',
    analysis_role: 'product',
  };
  const substrate = {
    ...glucose,
    id: 'aaaaaaaa-1111-4222-8333-444444444447',
    analysis_role: 'substrate',
  };
  const { api, user, saves } = await openResponses({ metrics: [metric] });
  api.on('get', '/api/metrics', ({ query }) => {
    const metrics =
      query.get('response_quantity') === 'harvest_titer' ? [metric] : [substrate, metric];
    return {
      metrics: metrics.map(listedMetricFixture),
      total: metrics.length,
      limit: 50,
      offset: 0,
    };
  });
  await user.click(await screen.findByRole('button', { name: 'Product at harvest' }));
  const draft = within(screen.getByRole('group', { name: 'New response 1' }));
  expect(draft.getByLabelText('Label')).toHaveValue('Product at harvest');
  expect(draft.getByLabelText('Calculation')).toBeDisabled();
  expect(draft.getByLabelText('Event kind')).toBeDisabled();
  expect(draft.getByLabelText('Observation to take')).toBeDisabled();
  const tolerance = draft.getByLabelText('Tolerance (hours, inclusive) · Default');
  expect(tolerance).toBeDisabled();
  expect(tolerance).toHaveValue('6');
  await user.click(draft.getByLabelText('Primary response'));
  await user.click(draft.getByLabelText('Metric'));
  const product = await screen.findByRole('option', { name: /Titer/ });
  expect(api.lastRequest('get', '/api/metrics').query.get('response_quantity')).toBe(
    'harvest_titer'
  );
  expect(screen.queryByRole('option', { name: /Glucose/ })).not.toBeInTheDocument();
  await user.click(product);
  await user.selectOptions(draft.getByLabelText('Source'), 'measurements');
  expect(tolerance).toHaveValue('0.5');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await screen.findByText('Response changes saved.');

  expect(saves()[0][0]).toMatchObject({
    responses: [
      {
        label: 'Product at harvest',
        quantity: 'harvest_titer',
        spec: {
          input: {
            metric_id: ids.metric,
            source_kind: 'measurements',
            titer_basis: 'concentration',
          },
          selection: { window: { kind: 'event', event: { event_kind: 'final_harvest' } } },
          calculation: {
            method: 'event_value:v1',
            parameters: {
              selection: 'prior',
              tolerance_hours: 0.5,
              tolerance_rule: 'event_value_tolerance_by_source:v1',
            },
          },
        },
      },
    ],
  });
});
