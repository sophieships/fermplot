import { screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { navigation } from '@/__tests__/navigation-mock';
import { openRun, renderPage } from '@/__tests__/run-detail-page';
import type { RunDetail, runsAPI } from '@/lib/api/endpoints/runs';
import { APIError } from '@/lib/api/errors';
import { RunStatus } from '@/lib/run-status';
import type { Experiment } from '@/lib/validation/experiments.schema';

const runId = 'run-a';
const experimentId = 'ffffffff-1111-4222-8333-444444444444';

const state = vi.hoisted(() => ({
  get: vi.fn<typeof runsAPI.get>(),
  getEvents: vi.fn<typeof runsAPI.getEvents>(),
  getExperiment: vi.fn(),
  listAnalysisRuns: vi.fn(),
}));

vi.mock('@/lib/navigation', () => import('@/__tests__/navigation-mock'));

vi.mock(
  '@/lib/api/endpoints/runs',
  () =>
    ({
      runsAPI: {
        get: state.get,
        getConditional: vi.fn<typeof runsAPI.getConditional>(async (id, _etag, config) => ({
          notModified: false,
          data: await state.get(id, config),
          etag: null,
        })),
        getEvents: state.getEvents,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/runs')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { get: state.getExperiment },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock(
  '@/lib/api/endpoints/analysis',
  () =>
    ({
      analysisAPI: { list: state.listAnalysisRuns },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'principal:workspace', principal: null }),
}));

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    description: null,
    server_release: null,
    timezone: null,
    run_start_ts_utc: null,
    run_end_ts_utc: null,
    duration_hours: null,
    organism: null,
    strain: null,
    id: runId,
    name: 'Run A',
    status: RunStatus.COMPLETED,
    has_curated_generation: true,
    catalog_fingerprint: 'a'.repeat(64),
    data_revision: '0',
    origin_ts_utc: null,
    origin_kind: null,
    created_at: '2026-08-17T00:00:00Z',
    updated_at: '2026-08-17T00:00:00Z',
    metadata: {},
    experiment_id: experimentId,
    ...overrides,
  };
}

function experiment(overrides: Partial<Experiment> = {}): Experiment {
  return {
    id: experimentId,
    name: 'Glucose feed screen',
    description: 'Two-factor DOE',
    objective: null,
    experiment_type: 'unknown',
    program: null,
    legacy_status: null,
    owner_membership_id: null,
    predecessor_id: null,
    record_revision: '0',
    context_revision: '0',
    planned_unit_count: 0,
    bound_unit_count: 0,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,

    status: 'active',
    editable: true,
    run_count: 4,
    created_at: '2026-08-01T00:00:00Z',
    updated_at: '2026-08-02T00:00:00Z',
    ...overrides,
  };
}

// Re-queried on every attempt rather than captured once: resolving the name replaces the
// anchor element.
async function expectExperimentLinks(label: string): Promise<void> {
  await waitFor(() => {
    const links = screen.getAllByTestId('run-detail-experiment-link');
    expect(links).toHaveLength(2);
    for (const link of links) {
      expect(link).toHaveTextContent(label);
      expect(link.getAttribute('href')).toBe(`/experiments/${experimentId}`);
    }
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  openRun(runId);
  navigation.search = 'tab=overview';
  state.get.mockResolvedValue(run());
  state.getEvents.mockImplementation(async (runId) => ({ run_id: runId, events: [], total: 0 }));
  state.listAnalysisRuns.mockResolvedValue({
    analysis_runs: [],
    total: 0,
    has_more: false,
  });
});

describe('run detail experiment link', () => {
  it('labels the link with the experiment name and points it at the experiment page', async () => {
    state.getExperiment.mockResolvedValue(experiment());

    renderPage();

    await expectExperimentLinks('Glucose feed screen');
    expect(state.getExperiment).toHaveBeenCalledWith(experimentId, expect.anything());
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

  it.each([
    ['cannot be read', () => state.getExperiment.mockRejectedValue(new APIError(404, 'Not Found'))],
    ['has a blank name', () => state.getExperiment.mockResolvedValue(experiment({ name: '   ' }))],
  ])('keeps the link on the id prefix when the experiment %s', async (_case, stubExperiment) => {
    stubExperiment();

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
