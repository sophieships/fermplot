import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { runDataWireFixture, runDetailFixture } from '@/__tests__/fixtures/run';
import { derivedGas } from '@/__tests__/fixtures/run-gas';
import { jsonResponse } from '@/__tests__/json-response';
import { createTestQueryClient } from '@/__tests__/query-client';
import type { MetricPanelAssayPoint } from '@/components/charts/metric-panel-option';
import { renderPage } from '@/features/runs/__tests__/run-detail-page';
import type { GasSeries } from '@/lib/api/endpoints/run-gas';
import type { RunDataVariable } from '@/lib/api/endpoints/runs';
import { fixtureDescriptor, fixtureOrigin } from '@/lib/validation/__tests__/series-fixtures';
import { RunGasPanels } from '../run-gas-panels';

type RenderedSeries = { type: string; name: string; data: unknown[] };
const instances = vi.hoisted(() => ({
  dispatched: [] as unknown[][],
  series: [] as RenderedSeries[],
  plotLeft: new Map<unknown, number>(),
}));

// The real panels, with ECharts replaced: happy-dom cannot paint a canvas. Each instance
// maps 10 px to an hour across a 120 px grid from the 54 px y gutter of a 182 px plot, and
// records the actions it is sent.
vi.mock('echarts-for-react/lib/core', async () => {
  const { useLayoutEffect, useState } = await import('react');
  return {
    default: function Chart({
      onChartReady,
      option,
    }: {
      onChartReady: (chart: unknown) => void;
      option: { series: RenderedSeries[]; grid: { left: number } };
    }) {
      instances.series.push(...option.series);
      instances.plotLeft.set(option.series[0].name, option.grid.left);
      const [dispatched] = useState(() => {
        const actions: unknown[] = [];
        instances.dispatched.push(actions);
        return actions;
      });
      useLayoutEffect(() => {
        onChartReady({
          isDisposed: () => false,
          getOption: () => ({ dataZoom: [{ start: 0, end: 100 }] }),
          setOption: () => undefined,
          dispatchAction: (action: unknown) => dispatched.push(action),
          containPixel: (_finder: unknown, [x]: number[]) => x >= 54 && x <= 174,
          convertFromPixel: (_finder: unknown, x: number) => (x - 54) / 10,
          convertToPixel: (_finder: unknown, hours: number) => hours * 10 + 54,
        });
      }, [onChartReady, dispatched]);
      return <div />;
    },
  };
});

import { TestAuthProvider } from '@/__tests__/test-app';
import { MetricPanelGrid, type MetricPanelSpec } from '../metric-panel-grid';

function panel(name: string, overrides: Partial<MetricPanelSpec>): MetricPanelSpec {
  const points = overrides.points ?? [];
  return {
    descriptor: fixtureDescriptor(),
    descriptors: [fixtureDescriptor()],
    observationOrigins: points.map((_, index) => fixtureOrigin(index)),
    code: name.toLowerCase(),
    metricCode: name.toLowerCase(),
    name,
    unit: 'g/L',
    points,
    qualities: points.map(() => 'good' as const),
    chartPoints: points,
    gapSpans: [],
    assayPoints: [],
    flaggedPoints: [],
    toleranceHours: 3,
    footnote: 'showing 2 points',
    ...overrides,
  };
}

let plotBox: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  instances.dispatched = [];
  instances.series = [];
  instances.plotLeft.clear();
  plotBox = vi
    .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue(DOMRect.fromRect({ x: 0, y: 0, width: 182, height: 200 }));
});

afterEach(() => {
  plotBox.mockRestore();
  vi.unstubAllGlobals();
});

it('starts every linked plot at the gutter its widest tick labels need', async () => {
  const panels = [
    panel('Pressure', {
      points: [
        [0, 1013.0101],
        [6, 1013.0104],
      ],
    }),
    panel('Titer', {
      points: [
        [0, 0.1],
        [6, 1.2],
      ],
    }),
  ];
  const grid = (logMetrics?: ReadonlySet<string>) => (
    <MetricPanelGrid
      panels={panels}
      logMetrics={logMetrics}
      groupId="test-group"
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      events={[]}
      productionBand={null}
      slotColor={(slot) => `rgb(${slot}, 0, 0)`}
      seriesSlots={new Map()}
    />
  );
  const { rerender } = render(grid());
  await screen.findByRole('img', { name: 'Titer against elapsed hours' });
  expect(instances.plotLeft.get('Pressure')).toBeGreaterThan(54);
  expect(instances.plotLeft.get('Titer')).toBe(instances.plotLeft.get('Pressure'));

  rerender(grid(new Set(['pressure'])));
  expect([...instances.plotLeft.values()]).toEqual([54, 54]);
});

async function renderGridAndHoverGlucose(
  phPoints: MetricPanelAssayPoint[] = [
    { hours: 6, value: 6.8, quality: 'good', observation: 'S-06' },
  ]
) {
  render(
    <MetricPanelGrid
      panels={[
        panel('Glucose', {
          points: [
            [0, 1],
            [6, 2],
          ],
        }),
        panel('pH', {
          unit: null,
          assayPoints: phPoints,
        }),
      ]}
      groupId="test-group"
      xDomain={[0, 12]}
      xMode="relative"
      clockOriginMs={null}
      events={[]}
      productionBand={null}
      slotColor={(slot) => `rgb(${slot}, 0, 0)`}
      seriesSlots={
        new Map([
          ['glucose', 3],
          ['ph', 5],
        ])
      }
      onExportPanel={vi.fn()}
    />
  );
  const plot = await screen.findByRole('img', { name: 'Glucose against elapsed hours' });

  fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 114, clientY: 40 });
  fireEvent.pointerMove(plot, { clientX: 114, clientY: 40 });
  return plot;
}

function lastCursorHours(panel: number): number | null {
  const action = instances.dispatched[panel].at(-1) as {
    currTrigger?: string;
    axesInfo?: { value: number }[];
  };
  return action.currTrigger === 'leave' ? null : (action.axesInfo?.[0]?.value ?? null);
}

describe('MetricPanelGrid hover beside an assay-only panel (#587)', () => {
  it('keeps the card at the hovered curve’s hours', async () => {
    await renderGridAndHoverGlucose();

    const card = screen.getByTestId('metric-hover-card');
    expect(card).toHaveTextContent('6.0 h');
    expect(within(card).getByTestId('hover-row-value-glucose')).toHaveTextContent('2 g/L');
    expect(within(card).getByTestId('hover-row-value-ph')).toHaveTextContent('6.8');
  });

  it('draws the hovered panel’s time on every panel and names each row’s nearest observation (#1267)', async () => {
    render(
      <MetricPanelGrid
        panels={[
          panel('Glucose', {
            points: [
              [0, 1],
              [5, 2],
            ],
          }),
          panel('pH', {
            unit: null,
            assayPoints: [{ hours: 6, value: 6.8, quality: 'good' }],
          }),
        ]}
        groupId="test-group"
        xDomain={[0, 12]}
        xMode="relative"
        clockOriginMs={null}
        events={[]}
        productionBand={null}
        slotColor={(slot) => `rgb(${slot}, 0, 0)`}
        seriesSlots={new Map()}
        onExportPanel={vi.fn()}
      />
    );
    const plot = await screen.findByRole('img', { name: 'pH against elapsed hours' });

    fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: 134, clientY: 40 });
    fireEvent.pointerMove(plot, { clientX: 134, clientY: 40 });

    const card = screen.getByTestId('metric-hover-card');
    expect(card).toHaveTextContent('6.0 h');
    expect([lastCursorHours(0), lastCursorHours(1)]).toEqual([6, 6]);
    expect(within(card).getByTestId('hover-row-value-glucose')).toHaveTextContent(/^2 g\/L$/);
    expect(within(card).getByTestId('hover-row-detail-glucose')).toHaveTextContent(/^@ 5\.0 h$/);
    expect(within(card).getByTestId('hover-row-value-ph')).toHaveTextContent(/^6\.8$/);
    expect(within(card).queryByTestId('hover-row-detail-ph')).not.toBeInTheDocument();
  });

  it('names the event under the pointer and reads the panels at its hour (#76)', async () => {
    render(
      <MetricPanelGrid
        panels={[
          panel('Glucose', {
            points: [
              [0, 1],
              [6, 2],
              [12, 3],
            ],
          }),
        ]}
        groupId="test-group"
        xDomain={[0, 12]}
        xMode="relative"
        clockOriginMs={null}
        events={[
          { hours: 4.2, label: 'Antifoam addition', kind: 'antifoam_addition' },
          { hours: 9, label: 'Induction', kind: 'induction' },
        ]}
        productionBand={null}
        slotColor={(slot) => `rgb(${slot}, 0, 0)`}
        seriesSlots={new Map()}
        onExportPanel={vi.fn()}
      />
    );
    const plot = await screen.findByRole('img', { name: 'Glucose against elapsed hours' });
    const grid = screen.getByTestId('metric-panel-grid');

    // 98 px is 4.4 h: 2 px from the antifoam mark, and nearer 6 h than 0 h among the points.
    fireEvent.mouseMove(grid, { clientX: 98, clientY: 40 });
    fireEvent.pointerMove(plot, { clientX: 98, clientY: 40 });

    const card = screen.getByTestId('metric-hover-card');
    expect(lastCursorHours(0)).toBe(4.2);
    expect(card).toHaveTextContent('4.2 h');
    expect(within(card).getByTestId('hover-card-events')).toHaveTextContent(/^Antifoam addition$/);

    fireEvent.mouseMove(grid, { clientX: 114, clientY: 40 });
    fireEvent.pointerMove(plot, { clientX: 114, clientY: 40 });

    expect(lastCursorHours(0)).toBe(6);
    expect(screen.queryByTestId('hover-card-events')).not.toBeInTheDocument();
  });

  it('names the sample of the matched assay point and colours rows by series slot (#1265, #1266)', async () => {
    await renderGridAndHoverGlucose();

    const card = screen.getByTestId('metric-hover-card');
    expect(within(card).getByTestId('hover-row-detail-ph')).toHaveTextContent(/^S-06$/);
    const swatches = screen.getByTestId('hover-card-rows').querySelectorAll('line');
    expect([...swatches].map((swatch) => swatch.getAttribute('stroke'))).toEqual([
      'rgb(3, 0, 0)',
      'rgb(5, 0, 0)',
    ]);
  });

  it('counts the observations at the hovered time that the row does not show', async () => {
    await renderGridAndHoverGlucose([
      { hours: 6, value: 6.8, quality: 'good', observation: 'S-06 · HPLC' },
      { hours: 6, value: 7.1, quality: 'good', observation: 'S-07 · YSI' },
    ]);

    const card = screen.getByTestId('metric-hover-card');
    expect(within(card).getByTestId('hover-row-detail-ph')).toHaveTextContent(
      /^S-06 · HPLC \+1 more at this time$/
    );
  });

  it('hides the card when the pointer leaves the hovered panel', async () => {
    const plot = await renderGridAndHoverGlucose();

    fireEvent.pointerLeave(plot);

    expect(screen.queryByTestId('metric-hover-card')).not.toBeInTheDocument();
    expect([lastCursorHours(0), lastCursorHours(1)]).toEqual([null, null]);
  });
});

const runId = 'fb64ad55-addc-4113-95a4-f86131a42047';
const controllerRQ: RunDataVariable = {
  series_id: 'controller-rq',
  acquisition_id: 'controller',
  descriptor: fixtureDescriptor(runId, { unit_symbol: 'mol/mol' }),
  variable_name: 'rq',
  variable_display_name: 'Controller respiratory quotient (mol/mol)',
  unit: 'mol/mol',
  times: [0, 6, 12],
  values: [0.9, 1.242, 0.9],
  observation_origins: [fixtureOrigin(0), fixtureOrigin(1), fixtureOrigin(2)],
  qualities: ['good', 'good', 'good'],
  gap_after: [false, false, false],
  gap_reasons: [null, null, null],
  terminal_gap_reason: null,
  original_point_count: 3,
  downsampled: false,
  median_interval_hours: 6,
};

async function hoverGas(series: GasSeries[], chart: string, x: number) {
  vi.stubGlobal(
    'fetch',
    vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse({
        run_id: runId,
        series,
      })
    )
  );
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <TestAuthProvider>
        <RunGasPanels
          runId={runId}
          dataRevision="0"
          variables={[controllerRQ]}
          slotColor={() => 'red'}
        />
      </TestAuthProvider>
    </QueryClientProvider>
  );
  const plot = await screen.findByRole('img', { name: `${chart} against elapsed hours` });
  fireEvent.mouseMove(screen.getByTestId('metric-panel-grid'), { clientX: x, clientY: 40 });
  fireEvent.pointerMove(plot, { clientX: x, clientY: 40 });
  return screen.findByRole('tooltip');
}

it('renders the #486 off-gas values with Derived labels and the units from each series', async () => {
  const card = await hoverGas(
    [
      derivedGas('vessel_our', 'mol/h', 0.0586264),
      derivedGas('vessel_cer', 'mol/h', 0.0529374),
      derivedGas('rq', 'mol/mol', 0.902961),
      derivedGas('our', 'mmol/(L·h)', 29.3132),
    ],
    'OUR · Derived (mol/h)',
    54
  );
  expect(
    screen.getByRole('img', { name: 'CER · Derived (mol/h) against elapsed hours' })
  ).toBeVisible();
  expect(
    screen.getByRole('img', { name: 'RQ · Derived (mol/mol) against elapsed hours' })
  ).toBeVisible();
  expect(within(card).getByText('0.05863')).toHaveTextContent('0.05863 mol/h');
  expect(within(card).getByText('0.05294')).toHaveTextContent('0.05294 mol/h');
  expect(within(card).getByText('0.903')).toHaveTextContent('0.903 mol/mol');
  expect(within(card).getByText('29.31')).toHaveTextContent('29.31 mmol/(L·h)');
});

it('breaks the derived RQ curve at a refused observation and shows its reason on hover', async () => {
  const card = await hoverGas(
    [derivedGas('rq', 'mol/mol', 0.902961, { value: null, reason: 'oxygen_drop_below_threshold' })],
    'RQ · Derived (mol/mol)',
    114
  );
  expect(instances.series.find(({ name }) => name === 'RQ · Derived')).toMatchObject({
    data: [
      [0, 0.902961],
      [6, null],
      [12, 0.902961],
    ],
    connectNulls: false,
  });
  expect(within(card).getByText('Oxygen drop below threshold')).toBeVisible();
});

it('renders both transfer series and identifies a missing DO calibration', async () => {
  const card = await hoverGas(
    [
      derivedGas('oxygen_transfer_capacity', 'mmol/(L·h)', 77.506),
      derivedGas('kla', '1/h', 368.67, { value: null, reason: 'do_calibration_missing' }),
    ],
    'kLa (freshwater solubility at the calibration temperature and pressure) · Derived (1/h)',
    114
  );
  expect(
    screen.getByRole('img', {
      name: 'Transfer capacity · Derived (mmol/(L·h)) against elapsed hours',
    })
  ).toBeVisible();
  expect(within(card).getByText('Do calibration missing')).toBeVisible();
});

it('marks a reported mass-basis point and gives its flag in the controller’s hover row', async () => {
  const card = await hoverGas(
    [
      {
        metric: 'rq',
        origin: 'reported',
        unit: 'mol/mol',
        acquisition_id: 'controller',
        points: [
          { time_hours: 0, value: 0.9 },
          { time_hours: 6, value: 1.242, flag: 'consistent with a mass basis' },
          { time_hours: 12, value: 0.9 },
        ],
      },
    ],
    'Controller respiratory quotient · Reported (mol/mol)',
    114
  );
  expect(instances.series).toContainEqual(
    expect.objectContaining({
      type: 'scatter',
      symbol: 'triangle',
      data: [[6, 1.242]],
    })
  );
  expect(within(card).getByText('Controller respiratory quotient · Reported')).toBeVisible();
  expect(within(card).getByText('consistent with a mass basis')).toBeVisible();
});

const runEndpoint = `/api/runs/${runId}`;
const seriesEndpoint = `${runEndpoint}/gas-series`;

function mockRun(hasGasSource: boolean) {
  const responses: Record<string, unknown> = {
    [runEndpoint]: runDetailFixture({
      id: runId,
      data_revision: '7',
      has_gas_source: hasGasSource,
    }),
    [`${runEndpoint}/data`]: runDataWireFixture({ run_id: runId }),
    [`${runEndpoint}/assay-results`]: { assay_results: [], total: 0 },
    [`${runEndpoint}/events`]: { run_id: runId, events: [], total: 0 },
    [`${runEndpoint}/ingestions`]: { run_id: runId, jobs: [] },
    [`${runEndpoint}/metric-mappings`]: { total: 0 },
    [seriesEndpoint]: {
      series: [derivedGas('our', 'mol/h', 0.06), derivedGas('cer', 'mol/h', 0.05)],
    },
  };
  const fetchMock = vi.fn<typeof fetch>(async (url) => {
    const path = new URL(String(url)).pathname;
    if (!(path in responses)) throw new Error(`Unexpected request to ${path}`);
    return jsonResponse(responses[path]);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

it('does not request gas series on the Data tab without a gas source declaration', async () => {
  const fetchMock = mockRun(false);
  await renderPage(`/runs/${runId}?tab=data`);
  expect(await screen.findByRole('heading', { name: 'No measurements yet' })).toBeVisible();
  await act(async () => {
    await import('../run-gas-panels');
  });

  expect(fetchMock).not.toHaveBeenCalledWith(
    expect.stringContaining(seriesEndpoint),
    expect.anything()
  );
  expect(screen.queryByRole('heading', { name: 'Off-gas rates' })).not.toBeInTheDocument();
});

it('shows gas panels on the Data tab with a gas source declaration', async () => {
  const fetchMock = mockRun(true);
  await renderPage(`/runs/${runId}?tab=data`);

  const gas = await screen.findByRole('region', { name: 'Off-gas rates' });
  expect(
    await within(gas).findByRole('img', { name: 'OUR · Derived (mol/h) against elapsed hours' })
  ).toBeVisible();
  expect(
    await within(gas).findByRole('img', { name: 'CER · Derived (mol/h) against elapsed hours' })
  ).toBeVisible();
  expect(fetchMock).toHaveBeenCalledWith(
    expect.stringContaining(seriesEndpoint),
    expect.anything()
  );
});
