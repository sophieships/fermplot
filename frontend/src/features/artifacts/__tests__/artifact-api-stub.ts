import {
  type ApiFetchStub,
  inTurn,
  type RecordedRequest,
  type Reply,
  refusal,
} from '@/__tests__/fetch-stub';
import { ids } from '@/__tests__/fixtures/artifact-test-fixtures';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseDefinition, selectedMetricFixture } from '@/__tests__/fixtures/response';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { jsonResponse } from '@/__tests__/json-response';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import type { ArtifactRequestRead, ArtifactVersionRead } from '@/lib/api/endpoints/artifacts';

export const ARTIFACTS = '/api/artifacts';
export const ARTIFACT = '/api/artifacts/{artifact_id}';
export const VERSIONS = '/api/artifacts/{artifact_id}/versions';
export const REFRESH = '/api/artifacts/{artifact_id}/refresh';
export const ARCHIVE = '/api/artifacts/{artifact_id}/archive';
export const PREVIEW = '/api/artifacts/preview';
export const REQUESTS = '/api/artifact-materialization-requests';
export const REQUEST = '/api/artifact-materialization-requests/{request_id}';
export const CANCEL_REQUEST = '/api/artifact-materialization-requests/{request_id}/cancel';

export const METRIC_ID = '88888888-8888-4888-8888-888888888888';

export const pending = () => new Promise<never>(() => undefined);
export const unavailable = () => new Response(null, { status: 503 });

/** Answers a read with the revision its next command must name in `If-Match`. */
export function versioned({ data, etag }: { data: unknown; etag: string }): Response {
  return jsonResponse(data, { headers: { ETag: etag } });
}

/** Gives each reply in turn to reads naming the fixture artifact; no other artifact exists. */
export function forArtifact<T>(...replies: [Reply<T>, ...Reply<T>[]]) {
  const reply = inTurn(...replies);
  return (request: RecordedRequest) => {
    const named = request.pathParams.artifact_id ?? request.query.get('artifact_id');
    return named === ids.artifact ? reply(request) : refusal(404, { code: 'not_found' });
  };
}

/** What a command sent: its target, body, idempotency key and revision precondition. */
export function sent({ path, body, headers }: RecordedRequest) {
  return { path, body, key: headers.get('Idempotency-Key'), etag: headers.get('If-Match') };
}

export function requestPage(...items: ArtifactRequestRead[]) {
  return { schema_version: 1 as const, items, next_cursor: null };
}

export function versionPage(items: ArtifactVersionRead[], next: string | null = null) {
  return { schema_version: 1 as const, items, next_cursor: next };
}

/** Answers what the run, metric, experiment and response pickers of a definition form read. */
export function stubPickers(api: ApiFetchStub) {
  const runs = [runListItemFixture({ id: ids.run, name: 'Fed-batch 12' })];
  const experiments = [experimentFixture({ id: ids.experiment, name: 'Titer study' })];
  api.on('get', '/api/runs', { runs, total: 1, limit: 50, offset: 0 });
  api.on(
    'get',
    '/api/runs/{run_id}/acquisitions',
    runAcquisitionPageFixture({ run_id: ids.run, acquisitions: [] })
  );
  api.on('get', '/api/metric-types/selected', {
    metrics: [selectedMetricFixture({ id: METRIC_ID })],
    catalogue_epoch: '1',
  });
  api.on('get', '/api/metrics', {
    metrics: [metricFixture('titer', 'Titer', { id: METRIC_ID })],
    total: 1,
    limit: 50,
    offset: 0,
  });
  api.on('get', '/api/experiments', {
    experiments,
    total: 1,
    limit: 50,
    offset: 0,
  });
  api.on('get', '/api/experiments/{experiment_id}/responses', ({ pathParams }) =>
    versioned({
      data: {
        responses: [responseDefinition({ id: ids.response, label: 'Final titer' })],
        total: 1,
        limit: 20,
        offset: 0,
      },
      etag: `"experiment:${pathParams.experiment_id}:1"`,
    })
  );
}
