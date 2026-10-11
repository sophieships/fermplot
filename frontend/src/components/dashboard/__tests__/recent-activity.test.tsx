import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import type { AnalysisRunListItem } from '@/lib/validation/analysis.schema';
import type { IngestionJobListItem } from '@/lib/validation/ingestion.schema';
import type { RunSummary } from '@/lib/validation/runs.schema';
import { RecentActivity } from '../recent-activity';

function run(id: string, name: string, createdAt: string): RunSummary {
  return {
    id,
    name,
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: createdAt,
    program: null,
    site: null,
    scale_l: null,
    organism: null,
    product: null,
    model_key: null,
    operation_mode: null,
    anomaly_profile: null,
    campaign: null,
    seed: null,
    tags: null,
  };
}

function ingestion(
  id: string,
  createdAt: string,
  overrides: Partial<IngestionJobListItem> = {}
): IngestionJobListItem {
  return {
    id,
    data_source_id: `ds-${id}`,
    status: 'completed',
    created_at: createdAt,
    run_id: `run-${id}`,
    run_name: `Run ${id}`,
    filename: `${id}.csv`,
    ...overrides,
  };
}

function analysisRun(
  id: string,
  createdAt: string,
  overrides: Partial<AnalysisRunListItem> = {}
): AnalysisRunListItem {
  return {
    id,
    run_id: `run-${id}`,
    analysis_type: 'growth_rate',
    method_version: 'v1',
    status: 'completed',
    created_at: createdAt,
    created_by: null,
    ...overrides,
  };
}

const mocks = vi.hoisted(() => ({
  activity: {
    runs: [] as RunSummary[],
    ingestions: [] as IngestionJobListItem[],
    analysisRuns: [] as AnalysisRunListItem[],
    isLoading: false,
    isError: false,
    error: null as unknown,
    refetch: vi.fn(),
  },
}));

vi.mock('@/features/dashboard/hooks/use-dashboard-data', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/features/dashboard/hooks/use-dashboard-data')>()),
  useDashboardActivity: () => mocks.activity,
}));

function rowTexts(): string[] {
  return screen.getAllByRole('listitem').map((item) => item.textContent ?? '');
}

beforeEach(() => {
  mocks.activity = {
    runs: [],
    ingestions: [],
    analysisRuns: [],
    isLoading: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
  };
});

describe('RecentActivity', () => {
  it('interleaves the three sources newest first and links each to its run', () => {
    mocks.activity.runs = [run('r1', 'Fed-batch A', '2026-08-14T09:00:00Z')];
    mocks.activity.ingestions = [ingestion('i1', '2026-08-15T12:00:00Z')];
    mocks.activity.analysisRuns = [
      analysisRun('a1', '2026-08-13T08:00:00Z', { created_by: 'scientist@fermplot.local' }),
    ];
    render(<RecentActivity />);

    const texts = rowTexts();
    expect(texts[0]).toContain('Ingestion completed');
    expect(texts[0]).toContain('i1.csv');
    expect(texts[1]).toContain('Run created');
    expect(texts[1]).toContain('Fed-batch A');
    expect(texts[2]).toContain('Analysis completed');
    expect(texts[2]).toContain('scientist@fermplot.local');

    expect(screen.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual([
      '/runs/run-i1',
      '/runs/r1',
      '/runs/run-a1',
    ]);
  });

  it.each([
    [null],
    [''],
  ])('falls back to the run name when the job has no filename (%p)', (filename) => {
    mocks.activity.ingestions = [
      ingestion('i2', '2026-08-15T12:00:00Z', { filename, run_name: 'Fed-batch B' }),
    ];
    render(<RecentActivity />);

    expect(screen.getByText('Fed-batch B')).toBeInTheDocument();
  });

  it('keeps the ten newest across sources rather than the first ten it merged', () => {
    mocks.activity.runs = Array.from({ length: 10 }, (_, index) =>
      run(`r${index}`, `Run ${index}`, `2026-08-${String(index + 1).padStart(2, '0')}T00:00:00Z`)
    );
    mocks.activity.ingestions = Array.from({ length: 10 }, (_, index) =>
      ingestion(`i${index}`, `2026-08-${String(index + 11).padStart(2, '0')}T00:00:00Z`)
    );
    render(<RecentActivity />);

    const timestamps = screen
      .getAllByRole('listitem')
      .map((item) => item.querySelector('time')?.getAttribute('datetime') ?? '');

    expect(timestamps).toHaveLength(10);
    expect(timestamps).toEqual([...timestamps].sort().reverse());
    expect(timestamps.every((timestamp) => timestamp >= '2026-08-11')).toBe(true);
  });

  it('prints each timestamp in the en-GB form and an unparseable one as a dash', () => {
    mocks.activity.runs = [
      run('r1', 'Fed-batch A', '2025-02-19T12:00:00Z'),
      run('r2', 'Fed-batch B', 'not-a-date'),
    ];
    render(<RecentActivity />);

    const timeOf = (name: string) =>
      screen
        .getAllByRole('listitem')
        .find((item) => item.textContent?.includes(name))
        ?.querySelector('time')?.textContent;
    expect(timeOf('Fed-batch A')).toMatch(/^19 Feb 2025, \d{2}:\d{2} .+$/);
    expect(timeOf('Fed-batch B')).toBe('--');
  });

  it('renders an analysis run with no run to link to as plain text', () => {
    mocks.activity.analysisRuns = [analysisRun('a1', '2026-08-13T08:00:00Z', { run_id: null })];
    render(<RecentActivity />);

    expect(screen.getByRole('listitem')).toBeInTheDocument();
    expect(screen.queryAllByRole('link')).toHaveLength(0);
  });

  it('renders skeletons rather than an empty state while the sources load', () => {
    mocks.activity = { ...mocks.activity, isLoading: true };
    const { container } = render(<RecentActivity />);

    expect(container.querySelectorAll('[data-slot="skeleton"]').length).toBeGreaterThan(0);
    expect(screen.queryByText('No activity yet — upload a CSV to get started')).toBeNull();
  });

  it('invites a first upload when the workspace has no activity', () => {
    render(<RecentActivity />);

    expect(screen.getByText('No activity yet — upload a CSV to get started')).toBeInTheDocument();
    expect(screen.queryAllByRole('listitem')).toHaveLength(0);
  });

  it('renders no avatar images for any activity source', () => {
    mocks.activity.runs = [run('r1', 'Fed-batch A', '2026-08-14T09:00:00Z')];
    const { container } = render(<RecentActivity />);

    expect(container.querySelectorAll('img[src^="/avatars/"]')).toHaveLength(0);
  });

  it('offers a retry when the activity sources fail to load', async () => {
    const refetch = vi.fn();
    mocks.activity = {
      ...mocks.activity,
      isError: true,
      error: new Error('Activity unreachable'),
      refetch,
    };
    render(<RecentActivity />);

    expect(screen.getByText('Activity unreachable')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(refetch).toHaveBeenCalledTimes(1);
  });
});
