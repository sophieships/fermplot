import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { ids } from '@/__tests__/fixtures/artifact-test-fixtures';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseDefinition, selectedMetricFixture } from '@/__tests__/fixtures/response';
import { runAcquisitionPageFixture, runListItemFixture } from '@/__tests__/fixtures/run';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { versioned } from './board-api-stub';

export const METRIC_ID = '88888888-8888-4888-8888-888888888888';
export const RUN_B = '7f2bcdaa-787f-49f6-8a05-9d44dd3f7699';
export const RUN_A = '64810e7e-e135-4bac-88bb-76d9e68a1663';

export function serveExperiments(
  api: ApiFetchStub,
  ...experiments: ReturnType<typeof experimentFixture>[]
) {
  const total = experiments.length;
  api.on('get', '/api/experiments', { experiments, total, limit: 50, offset: 0 });
}

/** Answers what the run, metric, experiment and response slots of a template read. */
export function stubPickers(api: ApiFetchStub) {
  const runs = [
    runListItemFixture({ id: RUN_A, name: 'Fed-batch 12' }),
    runListItemFixture({ id: RUN_B, name: 'Fed-batch 13' }),
  ];
  api.on('get', '/api/runs', { runs, total: 2, limit: 50, offset: 0 });
  api.on('get', '/api/runs/{run_id}/acquisitions', runAcquisitionPageFixture({ acquisitions: [] }));
  api.on('get', '/api/metric-types/selected', {
    metrics: [selectedMetricFixture({ id: METRIC_ID })],
    catalogue_epoch: '1',
  });
  const metrics = [metricFixture('titer', 'Titer', { id: METRIC_ID })];
  api.on('get', '/api/metrics', { metrics, total: 1, limit: 50, offset: 0 });
  serveExperiments(api, experimentFixture({ id: ids.experiment, name: 'Titer study' }));
  const responses = [responseDefinition({ id: ids.response, label: 'Final titer' })];
  api.on('get', '/api/experiments/{experiment_id}/responses', ({ pathParams }) =>
    versioned({
      data: { responses, total: 1, limit: 20, offset: 0 },
      etag: `"experiment:${pathParams.experiment_id}:1"`,
    })
  );
}
