import { act, render, screen } from '@testing-library/react';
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

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: { getData: vi.fn() },
}));

vi.mock('@/lib/api/endpoints/samples', () => ({
  samplesAPI: { listAllRun: vi.fn() },
  assayResultsAPI: { listAllRun: vi.fn() },
}));

import { DataTab } from '@/features/runs/components/data-tab';
import { runsAPI } from '@/lib/api/endpoints/runs';
import { assayResultsAPI, samplesAPI } from '@/lib/api/endpoints/samples';

const sample = { id: 'sample-501', sample_code: 'S-501' };
const assayResult = { id: 'result-501', metric_display_name: 'Later-page glucose' };

describe('DataTab assay overlay', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(runsAPI.getData).mockResolvedValue({ run_id: 'run-1' } as never);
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
      .mockResolvedValueOnce({ run_id: 'new-run' } as never);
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
      resolveOldData({ run_id: 'old-run' });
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
