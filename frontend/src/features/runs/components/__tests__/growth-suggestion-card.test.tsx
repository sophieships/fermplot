import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import { fixtureDescriptor } from '@/lib/validation/__tests__/series-fixtures';
import { GrowthSuggestionCard } from '../growth-suggestion-card';
import {
  DCW_METRIC,
  fixtureGrowthSuggestion,
  fixtureSuggestedGrowth,
  fixtureSuggestionAcquisition,
  fixtureSuggestionCandidate,
  SUGGESTION_RUN_ID,
  VCD_METRIC,
} from './growth-suggestion-fixtures';

const OD_METRIC_ID = '123e4567-e89b-42d3-a456-426614174012';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: { growthSuggestion: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock('@/features/runs/hooks/use-run-data', () => ({
  useRunData: () => ({
    availableVariables: [
      {
        descriptor: fixtureDescriptor(SUGGESTION_RUN_ID, { metric_id: OD_METRIC_ID }),
        variable_display_name: 'OD 600 (AU)',
        unit: 'AU',
      },
    ],
  }),
}));

const { runsAPI } = await import('@/lib/api/endpoints/runs');
const read = vi.mocked(runsAPI.growthSuggestion);

function renderCard() {
  return render(
    <QueryClientProvider client={createTestQueryClient()}>
      <GrowthSuggestionCard
        runId={SUGGESTION_RUN_ID}
        dataRevision="3"
        catalogFingerprint={'a'.repeat(64)}
      />
    </QueryClientProvider>
  );
}

async function chooseMetric(name: string) {
  await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
  await userEvent.click(await screen.findByRole('option', { name }));
}

beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('GrowthSuggestionCard', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    read.mockResolvedValue(fixtureSuggestedGrowth());
  });

  it('shows the exploratory rate and fit diagnostics without uncertainty', async () => {
    renderCard();

    const result = await screen.findByTestId('growth-suggestion-result');
    expect(result).toHaveTextContent('SeriesDry Cell Weight (g/L)');
    expect(result).toHaveTextContent('Window2 to 6.5 h');
    expect(result).toHaveTextContent('Exploratory log-linear rate of Dry Cell Weight0.4167 1/h');
    expect(result).toHaveTextContent('Doubling time of Dry Cell Weight1.664 h');
    expect(result).toHaveTextContent('R²0.9988');
    expect(result).toHaveTextContent('n6');
    expect(screen.getByTestId('growth-suggestion-card')).not.toHaveTextContent(
      /standard error|interval|±|\b0\.004\b/i
    );
    expect(
      screen.getByText(
        'Feed dilution makes a concentration rate read low, and evaporation makes it read high.'
      )
    ).toBeVisible();
    expect(screen.getByText('Suggested from the data. Not declared and not saved.')).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'Metric' })).toHaveTextContent('Dry Cell Weight');
  });

  it('says why a chosen window has no rate', async () => {
    const body = fixtureSuggestedGrowth();
    read.mockResolvedValue({
      ...body,
      rate: body.rate && {
        ...body.rate,
        value: null,
        doubling_time_hours: null,
        r_squared: null,
        outcome: 'missing',
        reason: 'insufficient_points',
      },
    });
    renderCard();

    const result = await screen.findByTestId('growth-suggestion-result');
    expect(result).toHaveTextContent(
      'Log-linear rate of Dry Cell WeightNo rate: insufficient_points'
    );
    expect(result).toHaveTextContent('Doubling time of Dry Cell Weight--');
  });

  it('shows no number when the search finds no window', async () => {
    read.mockResolvedValue(fixtureGrowthSuggestion({ outcome: 'no_window', metric: DCW_METRIC }));
    renderCard();

    expect(await screen.findByText('No exponential window found')).toBeInTheDocument();
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
  });

  it('refuses a log-linear rate on a unit with an offset', async () => {
    read.mockResolvedValue(
      fixtureGrowthSuggestion({
        outcome: 'log_unit_incompatible',
        metric: { id: OD_METRIC_ID, code: 'temperature', name: 'Temperature' },
        acquisition: fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174023'),
        unit: 'C',
      })
    );
    renderCard();

    expect(
      await screen.findByText('No log-linear rate of Temperature (°C): its unit has an offset')
    ).toBeInTheDocument();
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
    expect(
      screen.queryByText(
        'Feed dilution makes a concentration rate read low, and evaporation makes it read high.'
      )
    ).not.toBeInTheDocument();
  });

  it('shows no number when the search stops at its budget', async () => {
    read.mockResolvedValue(
      fixtureGrowthSuggestion({ outcome: 'search_budget_exceeded', metric: DCW_METRIC })
    );
    renderCard();

    expect(
      await screen.findByText('Series too long and noisy to search for a window')
    ).toBeInTheDocument();
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
  });

  it('offers the metrics with data when the run has no biomass metric', async () => {
    renderCardWith(fixtureGrowthSuggestion());

    expect(await screen.findByText('No biomass metric on this run')).toBeInTheDocument();
    read.mockResolvedValue(
      fixtureSuggestedGrowth({
        metric: { id: OD_METRIC_ID, code: 'od_600', name: 'OD 600' },
        unit: 'AU',
      })
    );
    await chooseMetric('OD 600');

    expect(await screen.findByTestId('growth-suggestion-result')).toHaveTextContent(
      'SeriesOD 600 (AU)'
    );
    expect(read).toHaveBeenLastCalledWith(
      SUGGESTION_RUN_ID,
      { metric_id: OD_METRIC_ID, quality: 'good' },
      expect.anything()
    );
  });

  it('asks for a metric when the run has more than one biomass metric', async () => {
    renderCardWith(
      fixtureGrowthSuggestion({
        outcome: 'metric_choice_required',
        candidates: [
          fixtureSuggestionCandidate(DCW_METRIC),
          fixtureSuggestionCandidate(VCD_METRIC),
        ],
      })
    );

    expect(await screen.findByText('More than one biomass metric')).toBeInTheDocument();
    expect(screen.getByRole('combobox', { name: 'Metric' })).toHaveTextContent('Choose a metric');
    read.mockResolvedValue(fixtureSuggestedGrowth({ metric: VCD_METRIC, unit: 'cells/mL' }));
    await chooseMetric('Viable Cell Density');

    expect(await screen.findByTestId('growth-suggestion-result')).toHaveTextContent(
      'SeriesViable Cell Density (cells/mL)'
    );
    expect(read).toHaveBeenLastCalledWith(
      SUGGESTION_RUN_ID,
      { metric_id: VCD_METRIC.id, quality: 'good' },
      expect.anything()
    );
  });

  it('lists the series when the metric has more than one', async () => {
    renderCardWith(
      fixtureGrowthSuggestion({
        outcome: 'series_choice_required',
        metric: DCW_METRIC,
        candidates: [
          fixtureSuggestionCandidate(
            DCW_METRIC,
            fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174021', 'Probe A')
          ),
          fixtureSuggestionCandidate(
            DCW_METRIC,
            fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174022', 'Probe B')
          ),
        ],
      })
    );

    const series = await screen.findByTestId('growth-suggestion-series');
    const items = within(series).getAllByRole('listitem');
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent('Probe A');
    expect(items[1]).toHaveTextContent('Probe B');
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
  });

  it('reads suspect points only after the user includes them', async () => {
    renderCard();
    await screen.findByTestId('growth-suggestion-result');
    expect(read).toHaveBeenLastCalledWith(
      SUGGESTION_RUN_ID,
      { metric_id: undefined, quality: 'good' },
      expect.anything()
    );

    await userEvent.click(screen.getByRole('checkbox', { name: 'Include suspect points' }));

    await waitFor(() =>
      expect(read).toHaveBeenLastCalledWith(
        SUGGESTION_RUN_ID,
        { metric_id: undefined, quality: 'good,suspect' },
        expect.anything()
      )
    );
  });

  it('reports a failed read and reads again on request', async () => {
    read.mockRejectedValueOnce(
      new APIError(404, 'Not Found', { detail: 'Metric holds no number on this run' })
    );
    renderCard();

    expect(await screen.findByText('Metric holds no number on this run')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByTestId('growth-suggestion-result')).toBeInTheDocument();
  });
});

function renderCardWith(body: ReturnType<typeof fixtureGrowthSuggestion>) {
  read.mockResolvedValue(body);
  return renderCard();
}
