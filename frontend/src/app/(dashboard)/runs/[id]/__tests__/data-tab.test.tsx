import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';

vi.mock('@/components/charts/run-time-series-chart', () => ({
  RunTimeSeriesChart: ({
    data,
    layout,
    assayResults,
    samples,
  }: {
    data: { run_id: string };
    layout: PlotLayout;
    assayResults: Array<{ metric_display_name: string }>;
    samples: Array<{ sample_code: string }>;
  }) => (
    <div
      data-testid="chart"
      data-hidden={layout.hidden.join(',')}
      data-axes={layout.axes.map((axis) => axis.variables.join('|')).join(';')}
    >
      {`${data.run_id};${assayResults.map((result) => result.metric_display_name).join(',')};`}
      {samples.map((sample) => sample.sample_code).join(',')}
    </div>
  ),
}));

// The real module pulls in ECharts; the tab only owes it a call.
vi.mock('@/components/charts/export-run-chart', () => ({
  exportRunChart: vi.fn(),
}));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ principal: { active_workspace: { id: 'ws-1' } } }),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { getData: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listAllRun: vi.fn() },
  assayResultsAPI: { listAllRun: vi.fn() },
}));

import { exportRunChart } from '@/components/charts/export-run-chart';
import { RUN_CHART_HEIGHT_CLASS } from '@/components/charts/run-chart-height';
import { defaultAxisAssignment } from '@/components/charts/run-time-series-layout';
import { DataTab } from '@/features/runs/components/data-tab';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const sample = { id: 'sample-501', sample_code: 'S-501' };
const assayResult = { id: 'result-501', metric_display_name: 'Later-page glucose' };
const variables = [
  {
    variable_name: 'DO',
    variable_display_name: 'Dissolved oxygen',
    unit: '%',
    times: [0, 1],
    values: [90, 80],
  },
  {
    variable_name: 'pH',
    variable_display_name: 'pH',
    unit: 'pH',
    times: [0, 1],
    values: [7, 6.9],
  },
];

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom
// does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('DataTab assay overlay', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.getData).mockImplementation(
      () =>
        // A fresh array per load, so "the layout survived" cannot pass on the
        // memo seeing the same identity twice.
        Promise.resolve({
          run_id: 'run-1',
          variables: variables.map((entry) => ({ ...entry })),
        }) as never
    );
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [sample],
      total: 501,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [assayResult],
      total: 501,
      truncated: false,
    } as never);
  });

  it('explains an ingestion that mapped no columns instead of drawing an empty chart', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue({
      run_id: 'run-1',
      variables: [],
    } as never);

    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText('This run has no measurements to chart')).toBeInTheDocument();
    expect(screen.getByText(/produced no mapped columns/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review column mapping' })).toHaveAttribute(
      'href',
      '/runs/run-1?tab=mappings'
    );
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
  });

  it('explains mapped columns that carried no plottable point', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue({
      run_id: 'run-1',
      variables: [
        { variable_name: 'DO', variable_display_name: 'DO', unit: '%', times: [], values: [] },
      ],
    } as never);

    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.getByText(/none of them carried a numeric value/)).toBeInTheDocument();
  });

  it('says how much of each variable the server dropped', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue({
      run_id: 'run-1',
      downsampled: true,
      downsample_method: 'minmax',
      variables: [
        { ...variables[0], original_point_count: 50_000, downsampled: true },
        { ...variables[1], original_point_count: 2, downsampled: false },
      ],
    } as never);

    render(<DataTab runId="run-1" refreshKey={0} />);

    const notice = await screen.findByTestId('downsampling-notice');

    expect(notice).toHaveTextContent('Showing 2 of 50,000 points per variable — extrema preserved');
    // The shared Alert, so the notice reads the way every other banner does.
    expect(notice).toHaveAttribute('data-slot', 'alert');
  });

  it('stays quiet when the server returned every stored point', async () => {
    vi.mocked(runsAPI.getData).mockResolvedValue({
      run_id: 'run-1',
      downsampled: false,
      variables: variables.map((entry) => ({
        ...entry,
        original_point_count: entry.times.length,
        downsampled: false,
      })),
    } as never);

    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    expect(screen.queryByTestId('downsampling-notice')).not.toBeInTheDocument();
  });

  it('passes later-page samples and results to the chart', async () => {
    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('chart')).toHaveTextContent('run-1;Later-page glucose;S-501');
  });

  it('shows honest counts when the bounded overlay is incomplete', async () => {
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [sample],
      total: 5200,
      truncated: true,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [assayResult],
      total: 5100,
      truncated: true,
    } as never);

    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByText(/The assay overlay is incomplete/)).toHaveTextContent(
      'Loaded 1 of 5100 results. Loaded 1 of 5200 samples.'
    );
  });

  it('keeps run data visible and warns when a paginated overlay request fails', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(assayResultsAPI.listAllRun).mockRejectedValue(new Error('overlay failed'));

    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('chart')).toHaveTextContent('run-1;;S-501');
    expect(screen.getByText(/The assay overlay is incomplete/)).toHaveTextContent(
      'Assay results could not be loaded.'
    );
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  // #478: the chart is 300px tall below `md` and 450 above it, so a skeleton pinned
  // at 450 would leave the tab collapsing by 150px on a phone the moment the data
  // lands. Read from the chart's own constant, which is the point of it.
  it("reserves the chart's two heights while the data loads", async () => {
    const { container } = render(<DataTab runId="run-1" refreshKey={0} />);

    const skeleton = container.querySelector('[data-slot="skeleton"]');
    expect(skeleton).toHaveClass(...RUN_CHART_HEIGHT_CLASS.split(' '));
    // Let the load settle, so its state updates land inside this test.
    await screen.findByTestId('chart');
  });

  it('mounts the plot builder above the chart', async () => {
    render(<DataTab runId="run-1" refreshKey={0} />);

    const builder = await screen.findByRole('region', { name: 'Plot builder' });
    expect(builder).toHaveTextContent('Dissolved oxygen');
    expect(builder.compareDocumentPosition(screen.getByTestId('chart'))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING
    );
  });

  it('hands the chart the layout the builder edits', async () => {
    render(<DataTab runId="run-1" refreshKey={0} />);
    expect(await screen.findByTestId('chart')).toHaveAttribute('data-hidden', '');

    await userEvent.click(screen.getByLabelText('pH'));

    expect(screen.getByTestId('chart')).toHaveAttribute('data-hidden', 'pH');
  });

  // The two callbacks take different arguments but the same first one, so a
  // swap would typecheck; only driving the select end to end catches it.
  it('hands the chart a variable the builder moved to another axis', async () => {
    render(<DataTab runId="run-1" refreshKey={0} />);
    expect(await screen.findByTestId('chart')).toHaveAttribute('data-axes', 'DO;pH');

    await userEvent.click(screen.getByLabelText('Axis for Dissolved oxygen'));
    await userEvent.click(screen.getByRole('option', { name: 'Y2' }));

    expect(screen.getByTestId('chart')).toHaveAttribute('data-axes', 'pH|DO');
    expect(screen.getByTestId('chart')).toHaveAttribute('data-hidden', '');
  });

  // The Assays and Quality tabs reload the run's points by bumping `refreshKey`;
  // the layout is keyed by the run, so the reload must not undo the edit.
  it('keeps the layout across a refreshKey reload', async () => {
    const { rerender } = render(<DataTab runId="run-1" refreshKey={0} />);
    await screen.findByTestId('chart');
    await userEvent.click(screen.getByLabelText('pH'));

    rerender(<DataTab runId="run-1" refreshKey={1} />);

    expect(await screen.findByTestId('chart')).toHaveAttribute('data-hidden', 'pH');
  });

  it('ignores a superseded multi-page load', async () => {
    let resolveOldData: (value: unknown) => void = () => undefined;
    let resolveOldSamples: (value: unknown) => void = () => undefined;
    let resolveOldResults: (value: unknown) => void = () => undefined;
    const oldData = new Promise((resolve) => {
      resolveOldData = resolve;
    });
    const oldSamples = new Promise((resolve) => {
      resolveOldSamples = resolve;
    });
    const oldResults = new Promise((resolve) => {
      resolveOldResults = resolve;
    });
    vi.mocked(runsAPI.getData)
      .mockReturnValueOnce(oldData as never)
      .mockResolvedValueOnce({ run_id: 'new-run', variables } as never);
    vi.mocked(samplesAPI.listAllRun)
      .mockReturnValueOnce(oldSamples as never)
      .mockResolvedValueOnce({
        items: [{ id: 'new-sample', sample_code: 'NEW-SAMPLE' }],
        total: 1,
        truncated: false,
      } as never);
    vi.mocked(assayResultsAPI.listAllRun)
      .mockReturnValueOnce(oldResults as never)
      .mockResolvedValueOnce({
        items: [{ id: 'new-result', metric_display_name: 'New analyte' }],
        total: 1,
        truncated: false,
      } as never);
    const { rerender } = render(<DataTab runId="old-run" refreshKey={0} />);

    rerender(<DataTab runId="new-run" refreshKey={0} />);
    expect(await screen.findByTestId('chart')).toHaveTextContent('new-run;New analyte;NEW-SAMPLE');

    await act(async () => {
      resolveOldData({ run_id: 'old-run', variables });
      resolveOldSamples({
        items: [{ id: 'old-sample', sample_code: 'STALE-SAMPLE' }],
        total: 1,
        truncated: false,
      });
      resolveOldResults({
        items: [{ id: 'old-result', metric_display_name: 'Stale analyte' }],
        total: 1,
        truncated: false,
      });
      await Promise.all([oldData, oldSamples, oldResults]);
    });

    expect(screen.getByTestId('chart')).toHaveTextContent('new-run;New analyte;NEW-SAMPLE');
    expect(screen.getByTestId('chart')).not.toHaveTextContent('Stale');
  });
});

const runData = {
  run_id: 'run-1',
  run_name: 'Fed-batch Run 42',
  unified_time: [0, 1],
  variables: [
    {
      variable_name: 'DO',
      variable_display_name: 'Dissolved Oxygen',
      unit: '%',
      times: [0, 1],
      values: [98, 71],
    },
    {
      variable_name: 'pH',
      variable_display_name: 'pH',
      unit: 'pH',
      times: [0, 1],
      values: [7.0, 6.9],
    },
  ],
  metadata: {},
};

describe('DataTab chart export', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // clearAllMocks keeps implementations, and one test below installs a throwing one.
    vi.mocked(exportRunChart).mockReset();
    vi.mocked(runsAPI.getData).mockResolvedValue(runData as never);
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);
  });

  async function openExportMenu(): Promise<ReturnType<typeof userEvent.setup>> {
    const user = userEvent.setup();
    render(<DataTab runId="run-1" refreshKey={0} />);

    await user.click(await screen.findByRole('button', { name: 'Export' }));
    return user;
  }

  it.each([
    ['SVG (1200×400)', 'svg'],
    ['PNG (2400×800 @2x)', 'png'],
  ])('exports the run at the publication size from %s', async (item, format) => {
    const user = await openExportMenu();

    await user.click(screen.getByRole('menuitem', { name: item }));

    expect(exportRunChart).toHaveBeenCalledWith({
      data: runData,
      layout: defaultAxisAssignment(runData.variables),
      format,
      runName: 'Fed-batch Run 42',
    });
  });

  // The mounted chart draws assay results over the run series; an export that
  // quietly leaves them out is a different figure, not a smaller one.
  it('exports the assay overlay the chart is drawing', async () => {
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [sample],
      total: 1,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [assayResult],
      total: 1,
      truncated: false,
    } as never);
    const user = await openExportMenu();

    await user.click(screen.getByRole('menuitem', { name: 'SVG (1200×400)' }));

    expect(exportRunChart).toHaveBeenCalledWith(
      expect.objectContaining({
        overlay: { results: [assayResult], samples: [sample] },
      })
    );
  });

  // These runs get the empty state instead of a chart, so there is nothing to
  // export: the figure would be blank, or the option would have no axes at all.
  it.each([
    ['the run has no variables', []],
    ['no variable has points', [{ ...runData.variables[0], times: [], values: [] }]],
  ])('hides the export when %s', async (_case, variables) => {
    vi.mocked(runsAPI.getData).mockResolvedValue({ ...runData, variables } as never);
    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('run-data-empty-state')).toBeInTheDocument();
    expect(screen.queryByTestId('chart')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Export' })).not.toBeInTheDocument();
  });

  it('reports a failed export instead of dropping it', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(exportRunChart).mockImplementation(() => {
      throw new Error('renderer unavailable');
    });
    const user = await openExportMenu();

    await user.click(screen.getByRole('menuitem', { name: 'SVG (1200×400)' }));

    expect(
      await screen.findByText(
        'The chart could not be exported. Try again; if it keeps failing, reload the page.'
      )
    ).toBeVisible();
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  // A deploy under a long-lived tab fails the on-click chunk fetch first, and
  // retrying asks for the same replaced URL. The module is mocked here, so the
  // error's shape stands in for the rejected import.
  it('sends the user to reload when the export module cannot be fetched', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(exportRunChart).mockImplementation(() => {
      const chunkError = new Error('Loading chunk 2295 failed');
      chunkError.name = 'ChunkLoadError';
      throw chunkError;
    });
    const user = await openExportMenu();

    await user.click(screen.getByRole('menuitem', { name: 'SVG (1200×400)' }));

    expect(
      await screen.findByText(
        'The export tools could not be loaded. Reload the page and try again.'
      )
    ).toBeVisible();
    consoleError.mockRestore();
  });

  it('drops a stale export failure when the run data reloads', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(exportRunChart).mockImplementationOnce(() => {
      throw new Error('renderer unavailable');
    });
    const user = userEvent.setup();
    const { rerender } = render(<DataTab runId="run-1" refreshKey={0} />);
    await user.click(await screen.findByRole('button', { name: 'Export' }));
    await user.click(screen.getByRole('menuitem', { name: 'SVG (1200×400)' }));
    expect(
      await screen.findByText(
        'The chart could not be exported. Try again; if it keeps failing, reload the page.'
      )
    ).toBeVisible();

    rerender(<DataTab runId="run-1" refreshKey={1} />);

    expect(await screen.findByRole('button', { name: 'Export' })).toBeVisible();
    expect(
      screen.queryByText(
        'The chart could not be exported. Try again; if it keeps failing, reload the page.'
      )
    ).not.toBeInTheDocument();
    consoleError.mockRestore();
  });
});

// #478: the phone case. The tab's own containment landed in #397; what is new is
// that the plot builder no longer puts a chip-and-select row per variable in a
// 390px column.
describe('DataTab at phone width', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal('innerWidth', 390);
    vi.mocked(runsAPI.getData).mockResolvedValue(runData as never);
    vi.mocked(samplesAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);
    vi.mocked(assayResultsAPI.listAllRun).mockResolvedValue({
      items: [],
      total: 0,
      truncated: false,
    } as never);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('collapses the plot builder into its sheet', async () => {
    render(<DataTab runId="run-1" refreshKey={0} />);
    await screen.findByTestId('chart');

    expect(screen.getByTestId('plot-builder-sheet-trigger')).toBeInTheDocument();
    expect(screen.getByTestId('plot-builder-summary')).toHaveTextContent('2 shown · 2 axes');
    expect(screen.queryByTestId('plot-variable-DO')).not.toBeInTheDocument();
  });
});
