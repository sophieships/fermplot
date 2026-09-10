import {
  fixtureDescriptor,
  FIXTURE_ACQUISITION_ID,
  fixtureOrigin,
  fixtureRunReadFields,
} from '@/lib/validation/__tests__/series-fixtures';
import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataResponse, RunDataVariable } from '@/lib/validation/runs.schema';

// The real chart mounts ECharts on a canvas happy-dom cannot paint.
vi.mock('@/components/charts/run-time-series-chart', () => ({
  RunTimeSeriesChart: ({ data, layout }: { data: RunDataResponse; layout: PlotLayout }) => (
    <div
      data-testid="run-time-series-chart"
      data-variables={data.variables.map((variable) => variable.variable_name).join(',')}
      data-hidden={layout.hidden.join(',')}
      data-axes={layout.axes
        .map((axis) => `${axis.unit ?? ''}:${axis.variables.join('+')}`)
        .join(' | ')}
    />
  ),
}));

import { RunOverlayChart } from '../run-overlay-chart';

function variable(name: string, unit: string | null): RunDataVariable {
  return {
    acquisition_id: FIXTURE_ACQUISITION_ID,
    descriptor: fixtureDescriptor(undefined, { unit_symbol: unit }),
    observation_origins: [0, 6].map((_, index) => fixtureOrigin(index)),
    series_id: name,
    variable_name: name,
    variable_display_name: name.toUpperCase(),
    unit,
    times: [0, 6],
    values: [1, 2],
    qualities: ['good', 'good'],
    median_interval_hours: 6,
    gap_after: [false, false],
  };
}

const slotColor = (slot: number) => `rgb(${slot}, 0, 0)`;

function renderOverlay(variables: RunDataVariable[]) {
  const data: RunDataResponse = {
    ...fixtureRunReadFields,
    run_id: 'run-1',
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    samples: [],
    assay_results: [],
    sample_total: 0,
    assay_result_total: 0,
    events: [],
    phases: [],
    metric_definitions: [],
    unified_time: [0, 6],
    variables,
    quality_filter: ['good', 'suspect'],
    quality_exclusions: [],
    warnings: [],
  };
  return render(
    <RunOverlayChart
      data={data}
      variables={variables}
      assayResults={[]}
      samples={[]}
      slotColor={slotColor}
    />
  );
}

async function chart() {
  return await screen.findByTestId('run-time-series-chart');
}

describe('RunOverlayChart colour order', () => {
  it('keeps the chip order the chart colours by, whatever the units do', async () => {
    renderOverlay([
      variable('od_600', null),
      variable('titer', 'g/L'),
      variable('dry_cell_weight', null),
    ]);

    expect(await chart()).toHaveAttribute('data-variables', 'od_600,titer,dry_cell_weight');
  });

  it('groups the units in the layout instead, which names variables and cannot reorder', async () => {
    renderOverlay([
      variable('od_600', null),
      variable('titer', 'g/L'),
      variable('dry_cell_weight', null),
    ]);

    expect(await chart()).toHaveAttribute('data-axes', ':od_600+dry_cell_weight | g/L:titer');
  });

  it('hides what the one axis group could not take rather than dropping it', async () => {
    renderOverlay([
      variable('titer', 'g/L'),
      variable('viability', '%'),
      variable('temperature', 'C'),
      variable('feed_rate', 'g/L'),
    ]);

    const rendered = await chart();
    expect(rendered).toHaveAttribute('data-variables', 'titer,viability,temperature,feed_rate');
    expect(rendered).toHaveAttribute('data-hidden', 'temperature');
  });

  it('gives each axis the swatch its own first curve wears', async () => {
    renderOverlay([variable('titer', 'g/L'), variable('viability', '%')]);
    await chart();

    const swatches = screen
      .getByRole('region', { name: /Overlay/ })
      .querySelectorAll('header span[aria-hidden="true"]');

    expect(swatches).toHaveLength(2);
    expect(swatches[0]).toHaveStyle({ backgroundColor: 'rgb(0, 0, 0)' });
    expect(swatches[1]).toHaveStyle({ backgroundColor: 'rgb(1, 0, 0)' });
  });
});
