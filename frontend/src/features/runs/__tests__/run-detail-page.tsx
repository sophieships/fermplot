import { type RecordedRequest, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { runDetailFixture } from '@/__tests__/fixtures/run';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { type RenderAppOptions, renderApp } from '@/__tests__/test-app';
import RunDetailView from '@/features/runs/run-detail-view';
import type { RunEventsResponse } from '@/lib/api/endpoints/runs';
import type { components } from '@/lib/api/generated/openapi';

type Schemas = components['schemas'];

export const RUN = '/api/runs/{run_id}';
export const RUN_EVENTS = '/api/runs/{run_id}/events';
export const ANALYSIS_RUNS = '/api/analysis-runs';

export const analysisPage = (...analysis_runs: Schemas['AnalysisRunRead'][]) => ({
  analysis_runs,
  total: analysis_runs.length,
  limit: 20,
  offset: 0,
  has_more: false,
});

/** An event list holding one unassigned event with this label and description. */
export function oneEvent(eventType: string, description: string | null = null): RunEventsResponse {
  return {
    run_id: 'run-1',
    total: 1,
    events: [
      {
        id: `event-${eventType}`,
        event_type: eventType,
        event_kind: 'unassigned',
        kind_origin: {
          kind: 'default_rule',
          rule_id: 'event_kind_from_label',
          version: 1,
          source_label: eventType,
        },
        trigger: null,
        description,
        created_by: null,
        event_ts_utc: '2026-08-17T02:00:00Z',
        time_source: 'manual',
        created_at: '2026-08-17T02:00:00Z',
      },
    ],
  };
}

const emptyPage = { total: 0, limit: 1, offset: 0, has_more: false };

/** Answers each run its own reply, and a run that is not listed with a 404. */
export const forRun =
  <T,>(replies: Record<string, T>) =>
  ({ pathParams }: RecordedRequest) =>
    replies[pathParams.run_id] ?? refusal(404, 'Not Found');

/** Serves the run page a run with no event, analysis, assay or mapping. Its charts stay loading. */
export function serveRunPage(run = runDetailFixture()) {
  const api = stubApiFetch();
  api.on('get', '/api/notes/{subject}/{subject_id}', []);
  api.on('get', RUN, forRun({ [run.id]: run }));
  api.on('get', RUN_EVENTS, forRun({ [run.id]: { run_id: run.id, events: [], total: 0 } }));
  api.on('get', ANALYSIS_RUNS, analysisPage());
  api.on('get', '/api/runs/{run_id}/data', () => new Promise(() => {}));
  api.on('get', '/api/runs/{run_id}/quantities', []);
  api.on('get', '/api/runs/{run_id}/scale', {
    vessel_id: null,
    data_revision: run.data_revision,
    catalog_fingerprint: run.catalog_fingerprint,
    vessel_name: null,
    has_channels: false,
    window: null,
    reading_count: 0,
    suggested: null,
    points: [],
    means: [],
    assumptions: [],
    warning: null,
  });
  api.on('get', '/api/vessels', { items: [], next_cursor: null });
  api.on('get', '/api/runs/{run_id}/assay-results', {
    assay_results: [],
    ...emptyPage,
    next_cursor: null,
  });
  api.on('get', '/api/runs/{run_id}/metric-mappings', { mappings: [], ...emptyPage });
  api.on('get', '/api/operation-modes', [
    { code: 'fed_batch', label: 'Fed-batch', aliases: [], position: 2, retired_at: null },
  ]);
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
  return api;
}

export function renderPage(url: string, options: Omit<RenderAppOptions, 'url'> = {}) {
  return renderApp(<RunDetailView />, { ...options, url });
}
