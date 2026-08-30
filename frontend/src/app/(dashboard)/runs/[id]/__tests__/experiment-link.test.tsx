import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { type RenderResult, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/features/runs/types';
import { APIError } from '@/lib/api/errors';
import type { RequestConfig } from '@/lib/api/types';
import type { Experiment } from '@/lib/validation/experiments.schema';
import type { RunDetail } from '@/lib/validation/runs.schema';
import RunDetailPage from '../page';

const runId = 'run-a';
const experimentId = 'ffffffff-1111-4222-8333-444444444444';

const state = vi.hoisted(() => ({
  get: vi.fn(),
  getEvents: vi.fn(),
  getExperiment: vi.fn(),
  listAnalysisRuns: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useParams: () => ({ id: runId }),
  usePathname: () => `/runs/${runId}`,
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(''),
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    get: state.get,
    // The run-detail hook reads conditionally; delegate to the `get` stub these tests drive.
    getConditional: vi.fn(async (id: string, _etag?: string, config?: RequestConfig) => ({
      notModified: false as const,
      data: await state.get(id, config),
      etag: undefined,
    })),
    getEvents: state.getEvents,
  },
}));
vi.mock('@/lib/api/endpoints/experiments', () => ({
  experimentsAPI: { get: state.getExperiment },
}));
vi.mock('@/lib/api/endpoints/analysis', () => ({
  analysisAPI: { list: state.listAnalysisRuns },
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: runId,
    name: 'Run A',
    status: RunStatus.COMPLETED,
    data_revision: '0',
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    run_metadata: {},
    experiment_id: experimentId,
    ...overrides,
  };
}

function experiment(overrides: Partial<Experiment> = {}): Experiment {
  return {
    id: experimentId,
    name: 'Glucose feed screen',
    description: 'Two-factor DOE',
    status: 'active',
    run_count: 4,
    created_at: '2026-08-01T00:00:00Z',
    updated_at: '2026-08-02T00:00:00Z',
    ...overrides,
  };
}

function renderPage(): RenderResult {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<RunDetailPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

/**
 * Wait until both experiment links read `label`.
 *
 * Two links, deliberately: the header line and the overview Details row both used to print
 * the raw UUID, and both have to become the same link. They are re-queried on every attempt
 * rather than captured once, because resolving the name replaces the anchor element.
 */
async function expectExperimentLinks(label: string): Promise<void> {
  await waitFor(() => {
    const links = screen.getAllByTestId('run-detail-experiment-link');
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveTextContent(label);
      expect(link.getAttribute('href')).toBe(`/runs?experiment_id=${experimentId}`);
    }
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  state.get.mockResolvedValue(run());
  state.getEvents.mockResolvedValue({ events: [], total: 0 });
  state.listAnalysisRuns.mockResolvedValue({ analysis_runs: [], total: 0, has_more: false });
});

describe('run detail experiment link', () => {
  it("labels the link with the experiment name and points it at that experiment's runs", async () => {
    state.getExperiment.mockResolvedValue(experiment());

    renderPage();

    await expectExperimentLinks('Glucose feed screen');
    expect(state.getExperiment).toHaveBeenCalledWith(experimentId);
    // One request for two links: both reads share the query key, so the name is fetched once.
    expect(state.getExperiment).toHaveBeenCalledTimes(1);
  });

  it('falls back to a prefix of the id while the name is still loading', async () => {
    state.getExperiment.mockReturnValue(new Promise(() => {}));

    renderPage();

    await expectExperimentLinks('ffffffff');
    for (const link of screen.getAllByTestId('run-detail-experiment-link')) {
      expect(link).not.toHaveTextContent(experimentId);
    }
  });

  it('keeps the link when the experiment cannot be read', async () => {
    // What a stale id gets: the experiment was deleted between reading the run and reading
    // it, and a miss is one generic 404.
    state.getExperiment.mockRejectedValue(new APIError(404, 'Not Found'));

    renderPage();

    await waitFor(() => expect(state.getExperiment).toHaveBeenCalled());
    await expectExperimentLinks('ffffffff');
  });

  it('falls back to the id prefix for an experiment with a blank name', async () => {
    state.getExperiment.mockResolvedValue(experiment({ name: '   ' }));

    renderPage();

    await waitFor(() => expect(state.getExperiment).toHaveBeenCalled());
    await expectExperimentLinks('ffffffff');
  });

  it('reads no experiment for a run that belongs to none', async () => {
    state.get.mockResolvedValue(run({ experiment_id: null }));

    renderPage();

    await waitFor(() => expect(screen.getByTestId('run-detail-title')).toBeInTheDocument());
    expect(screen.queryByTestId('run-detail-experiment-link')).toBeNull();
    expect(state.getExperiment).not.toHaveBeenCalled();
  });
});
