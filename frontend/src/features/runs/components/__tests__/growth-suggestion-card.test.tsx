import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import {
  type ApiFetchStub,
  inTurn,
  type Reply,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { GrowthSuggestion } from '@/lib/api/endpoints/runs';
import { GrowthSuggestionCard } from '../growth-suggestion-card';
import {
  DCW_METRIC,
  fixtureGrowthSuggestion,
  fixtureSuggestedGrowth,
  fixtureSuggestionAcquisition,
  fixtureSuggestionCandidate,
  SUGGESTION_RUN_ID,
} from './growth-suggestion-fixtures';

const OD_METRIC = {
  id: '123e4567-e89b-42d3-a456-426614174012',
  code: 'od_600',
  name: 'Optical density (600nm)',
};
const GLUCOSE_METRIC = {
  id: '123e4567-e89b-42d3-a456-426614174013',
  code: 'glucose',
  name: 'Glucose concentration',
};

const SUGGESTION = '/api/runs/{run_id}/growth-suggestion';

async function renderCard(reply: Reply<GrowthSuggestion> = fixtureSuggestedGrowth()) {
  const api = stubApiFetch();
  api.on('get', SUGGESTION, reply);
  await renderApp(
    <GrowthSuggestionCard
      runId={SUGGESTION_RUN_ID}
      dataRevision="3"
      catalogFingerprint={'a'.repeat(64)}
    />
  );
  return api;
}

function lastQuery(api: ApiFetchStub) {
  const { pathParams, query } = api.lastRequest('get', SUGGESTION);
  expect(pathParams).toEqual({ run_id: SUGGESTION_RUN_ID });
  return Object.fromEntries(query);
}

async function chooseMetric(name: string) {
  await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
  await userEvent.click(await screen.findByRole('option', { name }));
}

describe('GrowthSuggestionCard', () => {
  it('shows the exploratory rate and fit diagnostics', async () => {
    await renderCard();

    const result = await screen.findByTestId('growth-suggestion-result');
    expect(result).toHaveTextContent('SeriesDry Cell Weight (g/L)');
    expect(result).toHaveTextContent('Window2 to 6.5 h');
    expect(result).toHaveTextContent('Exploratory log-linear rate of Dry Cell Weight0.4167 1/h');
    expect(result).toHaveTextContent('Doubling time of Dry Cell Weight1.664 h');
    expect(result).toHaveTextContent('R²0.9988');
    expect(result).toHaveTextContent('Standard error0.004 1/h');
    expect(result).toHaveTextContent('n6');
    expect(
      screen.queryByText('Window starts at the first reading and may include lag.')
    ).toBeNull();
    expect(
      screen.getByText(
        'Feed dilution makes a concentration rate read low, and evaporation makes it read high.'
      )
    ).toBeVisible();
    expect(screen.getByText('Suggested from the data. Not declared and not saved.')).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'Metric' })).toHaveTextContent('Dry Cell Weight');
  });

  it('flags a window that starts at the first reading', async () => {
    await renderCard(
      fixtureSuggestedGrowth({
        window: { start_hours: 0, end_hours: 6.5, starts_at_first_reading: true },
      })
    );

    expect(
      await screen.findByText('Window starts at the first reading and may include lag.')
    ).toBeVisible();
  });

  it('says why a chosen window has no rate', async () => {
    const body = fixtureSuggestedGrowth();
    await renderCard({
      ...body,
      rate: body.rate && {
        ...body.rate,
        value: null,
        doubling_time_hours: null,
        r_squared: null,
        standard_error: null,
        outcome: 'missing',
        reason: 'insufficient_points',
      },
    });

    const result = await screen.findByTestId('growth-suggestion-result');
    expect(result).toHaveTextContent(
      'Log-linear rate of Dry Cell WeightNo rate: insufficient_points'
    );
    expect(result).toHaveTextContent('Doubling time of Dry Cell Weight--');
    expect(result).toHaveTextContent('Standard error--');
  });

  it('shows no number when the search finds no window', async () => {
    await renderCard(fixtureGrowthSuggestion({ outcome: 'no_window', metric: DCW_METRIC }));

    expect(await screen.findByText('No exponential window found')).toBeInTheDocument();
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
  });

  it('refuses a log-linear rate on a unit with an offset', async () => {
    await renderCard(
      fixtureGrowthSuggestion({
        outcome: 'log_unit_incompatible',
        metric: {
          id: '123e4567-e89b-42d3-a456-426614174014',
          code: 'temperature',
          name: 'Temperature',
        },
        acquisition: fixtureSuggestionAcquisition('123e4567-e89b-42d3-a456-426614174023'),
        unit: 'C',
      })
    );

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
    await renderCard(
      fixtureGrowthSuggestion({ outcome: 'search_budget_exceeded', metric: DCW_METRIC })
    );

    expect(
      await screen.findByText('Series too long and noisy to search for a window')
    ).toBeInTheDocument();
    expect(screen.queryByTestId('growth-suggestion-result')).not.toBeInTheDocument();
  });

  it('offers the metrics with data when the run has no biomass metric', async () => {
    const message = 'No biomass, viable-cell or optical-density data on this run';
    const api = await renderCard(
      fixtureGrowthSuggestion({ message, available_metrics: [GLUCOSE_METRIC] })
    );

    expect(await screen.findByText(message)).toBeInTheDocument();
    api.on(
      'get',
      SUGGESTION,
      fixtureSuggestedGrowth({ available_metrics: [GLUCOSE_METRIC], metric: GLUCOSE_METRIC })
    );
    await chooseMetric('Glucose concentration');

    expect(await screen.findByTestId('growth-suggestion-result')).toHaveTextContent(
      'SeriesGlucose concentration (g/L)'
    );
    expect(lastQuery(api)).toEqual({ metric_id: GLUCOSE_METRIC.id, quality: 'good' });
  });

  it('shows the dry weight and optical density candidates on first open', async () => {
    const metrics = [DCW_METRIC, GLUCOSE_METRIC, OD_METRIC];
    const api = await renderCard(
      fixtureGrowthSuggestion({
        outcome: 'metric_choice_required',
        available_metrics: metrics,
        candidates: [fixtureSuggestionCandidate(DCW_METRIC), fixtureSuggestionCandidate(OD_METRIC)],
      })
    );

    expect(await screen.findByText('More than one biomass metric')).toBeInTheDocument();
    const candidates = screen.getByRole('list', { name: 'Biomass candidates' });
    expect(
      within(candidates)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual([DCW_METRIC.name, OD_METRIC.name]);
    expect(screen.getByRole('combobox', { name: 'Metric' })).toHaveTextContent('Choose a metric');
    api.on('get', SUGGESTION, fixtureSuggestedGrowth({ available_metrics: metrics }));
    await userEvent.click(screen.getByRole('combobox', { name: 'Metric' }));
    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual(
      metrics.map((metric) => metric.name)
    );
    await userEvent.click(screen.getByRole('option', { name: DCW_METRIC.name }));

    expect(await screen.findByTestId('growth-suggestion-result')).toHaveTextContent(
      'SeriesDry Cell Weight (g/L)'
    );
    expect(lastQuery(api)).toEqual({ metric_id: DCW_METRIC.id, quality: 'good' });
  });

  it('lists the series when the metric has more than one', async () => {
    await renderCard(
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
    const api = await renderCard();
    await screen.findByTestId('growth-suggestion-result');
    expect(lastQuery(api)).toEqual({ quality: 'good' });

    await userEvent.click(screen.getByRole('checkbox', { name: 'Include suspect points' }));

    await waitFor(() => expect(lastQuery(api)).toEqual({ quality: 'good,suspect' }));
  });

  it('reports a failed read and reads again on request', async () => {
    await renderCard(
      inTurn(refusal(404, 'Metric holds no number on this run'), fixtureSuggestedGrowth())
    );

    expect(await screen.findByText('Metric holds no number on this run')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByTestId('growth-suggestion-result')).toBeInTheDocument();
  });
});
