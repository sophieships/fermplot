import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { deferredReply } from '@/__tests__/fetch-stub';
import { runDataWireFixture, runDetailFixture } from '@/__tests__/fixtures/run';
import {
  ingestionJob,
  ingestionResult,
  ingestionSummary,
} from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import type { IngestionJobDetail } from '@/lib/api/endpoints/ingestions';
import {
  chooseUnit,
  confirmedGlucose,
  giveReason,
  glucoseMapping,
  JOB,
  MAPPING,
  MAPPINGS,
  mappingPage,
  REPROCESS,
  reprocessJob,
  serveMappingReview,
} from './mapping-review-fixtures';
import { RUN, renderPage, serveRunPage } from './run-detail-page';

const DATA = '/api/runs/{run_id}/data';
const run_id = glucoseMapping.run_id;

async function queueReprocess(withSibling = false) {
  const api = serveRunPage(runDetailFixture({ id: run_id, data_revision: '7' }));
  serveMappingReview(api, glucoseMapping);
  api.on('get', DATA, runDataWireFixture({ run_id }));
  const sibling = ingestionSummary({ id: 'job-2', data_source_id: 'file-2' });
  api.on('get', '/api/runs/{run_id}/ingestions', ({ query }) => ({
    run_id,
    jobs: withSibling && query.get('kind') === 'reprocess' ? [sibling] : [],
  }));
  api.on('get', '/api/runs/{run_id}/data-sources', {
    run_id,
    data_sources: [],
    total: 0,
    limit: 100,
    offset: 0,
  });
  api.on('patch', MAPPING, confirmedGlucose);
  api.on('post', REPROCESS, reprocessJob);
  const result = deferredReply<IngestionJobDetail>();
  api.on('get', JOB, result.promise);

  await renderPage(`/runs/${run_id}`, { auth: { role: 'technician' } });
  await waitFor(() => expect(api.lastRequest('get', DATA).query.get('rev')).toBe('7'));
  await userEvent.click(await screen.findByRole('tab', { name: /Mappings/ }));
  await chooseUnit(/^mg\/L/);
  await userEvent.click(screen.getByRole('button', { name: 'Confirm and reprocess' }));
  await userEvent.click(screen.getByRole('checkbox', { name: /Apply to unassigned columns/ }));
  await giveReason();
  await screen.findByText('GLC confirmed. Reprocessing the source.');

  const done = ingestionJob({
    ...reprocessJob,
    status: 'completed',
    result: ingestionResult({ run_id, data_revision: '8' }),
  });
  return {
    api,
    complete: () => act(async () => result.resolve(done)),
    fail: () =>
      act(async () => result.resolve(ingestionJob({ ...reprocessJob, status: 'failed' }))),
  };
}

it('refreshes cached Data when a reprocess finishes after leaving Mappings', async () => {
  const { api, complete } = await queueReprocess();
  await userEvent.click(screen.getByRole('tab', { name: 'Data' }));
  api.on('get', DATA, runDataWireFixture({ run_id, data_revision: '8' }));
  await complete();

  await waitFor(() => expect(api.lastRequest('get', DATA).query.get('rev')).toBe('8'));
});

it('uses the replacement mapping for the next edit when a reprocess finishes in Mappings', async () => {
  const { api, complete } = await queueReprocess();
  const next = {
    ...confirmedGlucose,
    id: 'dddddddd-dddd-dddd-dddd-dddddddddddd',
    is_confirmed: false,
  };
  api.on('get', MAPPINGS, mappingPage([next]));
  api.on('post', '/api/metric-mappings/{mapping_id}/confirm', { ...next, is_confirmed: true });
  await complete();

  await userEvent.click(await screen.findByRole('button', { name: 'Confirm' }));
  expect(
    api.lastRequest('post', '/api/metric-mappings/{mapping_id}/confirm').pathParams.mapping_id
  ).toBe(next.id);
});

it('keeps a failed source retry while other files of the layout finish in this run', async () => {
  const { api, fail } = await queueReprocess(true);
  api.on('get', MAPPINGS, mappingPage([confirmedGlucose]));
  api.on('get', RUN, runDetailFixture({ id: run_id, data_revision: '8' }));
  api.on('get', DATA, runDataWireFixture({ run_id, data_revision: '8' }));
  await fail();
  await screen.findByText('Reprocessing failed.');
  await userEvent.click(screen.getByRole('tab', { name: 'Data' }));
  await waitFor(() => expect(api.lastRequest('get', DATA).query.get('rev')).toBe('8'));
  await userEvent.click(screen.getByRole('tab', { name: /Mappings/ }));

  api.on('get', RUN, runDetailFixture({ id: run_id, data_revision: '9' }));
  api.on('get', DATA, runDataWireFixture({ run_id, data_revision: '9' }));
  api.on('get', '/api/runs/{run_id}/ingestions', { run_id, jobs: [] });
  api.on(
    'get',
    MAPPINGS,
    mappingPage([
      confirmedGlucose,
      {
        ...glucoseMapping,
        id: 'next-id',
        original_column: 'Later source',
      },
    ])
  );
  await screen.findByText('Later source', {}, { timeout: 5000 });
  expect(screen.getByRole('button', { name: 'Retry reprocess' })).toBeEnabled();
  await userEvent.click(screen.getByRole('tab', { name: 'Data' }));
  await waitFor(() => expect(api.lastRequest('get', DATA).query.get('rev')).toBe('9'));
});
