import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/components/charts/run-time-series-chart', () => ({
  RunTimeSeriesChart: ({
    data,
    assayResults,
    samples,
  }: {
    data: { run_id: string };
    assayResults: Array<{ metric_display_name: string }>;
    samples: Array<{ sample_code: string }>;
  }) => (
    <div data-testid="chart">
      {`${data.run_id};${assayResults.map((result) => result.metric_display_name).join(',')};`}
      {samples.map((sample) => sample.sample_code).join(',')}
    </div>
  ),
}));

// The real module pulls in ECharts; the tab only owes it a call.
vi.mock('@/components/charts/export-run-chart', () => ({
  exportRunChart: vi.fn(),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { getData: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listAllRun: vi.fn() },
  assayResultsAPI: { listAllRun: vi.fn() },
}));

import { exportRunChart } from '@/components/charts/export-run-chart';
import { defaultAxisAssignment } from '@/components/charts/run-time-series-layout';
import { DataTab } from '@/features/runs/components/data-tab';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const sample = { id: 'sample-501', sample_code: 'S-501' };
const assayResult = { id: 'result-501', metric_display_name: 'Later-page glucose' };

describe('DataTab assay overlay', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.getData).mockResolvedValue({ run_id: 'run-1', variables: [] } as never);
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
      .mockResolvedValueOnce({ run_id: 'new-run', variables: [] } as never);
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
      resolveOldData({ run_id: 'old-run', variables: [] });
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

  // The chart renders its own empty state for these runs; offering an export
  // beside it would write a blank figure, or throw on an option with no axes.
  it.each([
    ['the run has no variables', []],
    ['no variable has points', [{ ...runData.variables[0], times: [], values: [] }]],
  ])('hides the export when %s', async (_case, variables) => {
    vi.mocked(runsAPI.getData).mockResolvedValue({ ...runData, variables } as never);
    render(<DataTab runId="run-1" refreshKey={0} />);

    expect(await screen.findByTestId('chart')).toBeInTheDocument();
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
  // next/dynamic memoizes the rejection, so retrying cannot work. The module is
  // mocked here, so the error's shape stands in for the rejected import.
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
