import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { selectedMetricFixture } from '@/__tests__/fixtures/response';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { responseInputAPI } from '@/lib/api/endpoints/response-input-discovery';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { ResponseSpecFields } from '../components/response-spec-fields';
import { harvestTiterDraft } from '../lib/response-drafts';
import { buildSpec, type SpecDraft, specDraft } from '../lib/response-spec-drafts';
import { ids } from './study-results-fixtures';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock(
  '@/lib/api/endpoints/response-input-discovery',
  () =>
    ({ responseInputAPI: { metrics: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/response-input-discovery')
    >
);
vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({ metricsAPI: { list: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/metrics')
    >
);

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({ runsAPI: { eventKinds: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/runs')
    >
);

const selectedMetric = selectedMetricFixture({ id: ids.metric, is_active: false });

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(responseInputAPI.metrics).mockReset();
  vi.mocked(metricsAPI.list).mockReset();
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [selectedMetric],
    catalogue_epoch: '9',
  });
  vi.mocked(metricsAPI.list).mockResolvedValue({ metrics: [], total: 51 });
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
  vi.mocked(runsAPI.eventKinds).mockResolvedValue([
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
    vi.mocked(responseInputAPI.metrics).mockResolvedValue({
      metrics: [
        {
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
        },
      ],
      catalogue_epoch: '10',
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
    vi.mocked(responseInputAPI.metrics).mockResolvedValue({
      metrics: [{ ...selectedMetric, rate_choices: rateChoices }],
      catalogue_epoch: '10',
    });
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
    expect(responseInputAPI.metrics).toHaveBeenCalledWith([selectedMetric.id], expect.anything());
    await user.click(screen.getByLabelText('Metric'));
    await user.click(await screen.findByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(metricsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 50, limit: 50 }),
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      )
    );
    await user.type(screen.getByLabelText('Search metrics'), 'ethanol');
    await waitFor(() =>
      expect(metricsAPI.list).toHaveBeenLastCalledWith(
        expect.objectContaining({ search: 'ethanol', offset: 0, include_unreviewed: true }),
        expect.anything()
      )
    );
    await user.keyboard('{Escape}');
    expect(screen.getByLabelText('Metric')).toHaveTextContent('Titer (titer) · Inactive');
  });
});

it.each([
  ['temperature', String(1 / 6)],
  ['do', String(1 / 6)],
  ['ph', String(1 / 6)],
  ['product_concentration', '1'],
])('updates the shown harvest tolerance for an online %s metric', async (code, hours) => {
  const user = userEvent.setup();
  vi.mocked(responseInputAPI.metrics).mockResolvedValue({
    metrics: [{ ...selectedMetric, code }],
    catalogue_epoch: '9',
  });
  void renderWithProviders(<RateFields initial={harvestTiterDraft(1).spec} />);
  await screen.findByText(new RegExp(`\\(${code}\\)`));
  expect(screen.getByLabelText('Tolerance (hours, inclusive) · Default')).toHaveValue('4');
  await user.selectOptions(screen.getByLabelText('Source'), 'measurements');
  const tolerance = screen.getByLabelText('Tolerance (hours, inclusive) · Default');
  expect(tolerance).toHaveValue(hours);
  await user.clear(tolerance);
  await user.type(tolerance, '2');
  expect(screen.getByLabelText('Tolerance (hours, inclusive)')).toHaveValue('2');
});
