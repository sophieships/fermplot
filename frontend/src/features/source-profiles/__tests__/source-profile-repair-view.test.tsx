import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { inTurn, refusal } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import { metricFixture, unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { ingestionSummary } from '@/lib/api/endpoints/__tests__/ingestion-fixtures';
import { previewOf, STAGED_ID } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  PROFILE_ID,
  REVISION_ID,
  sourceProfile,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfile } from '@/lib/api/endpoints/source-profiles';
import { SourceProfileRepairView } from '../source-profile-repair-view';
import { key, PROFILE_URL, routes, stubProfileApi } from './profile-api-stub';

const APPLY = '/api/data-sources/{data_source_id}/channel-rules';

let api: ReturnType<typeof stubProfileApi>;

const LAYOUT = { target: 'timeseries', header: { find: ['Time (h)', 'OD 600'] } };
const ZONE = 'America/New_York';
const METRIC = {
  id: '99999999-9999-4999-8999-999999999991',
  name: 'Optical density',
  code: 'od_600',
};
const AU = unitFixture({
  id: '99999999-9999-4999-8999-999999999992',
  symbol: 'AU',
  name: 'Absorbance unit',
  unit_type: 'signal',
  base_unit_id: null,
});
const RULE = { action: 'metric', metric_id: METRIC.id, unit_id: AU.id } as const;
const STORED_RULE = {
  ...RULE,
  metric_fingerprint: 'a'.repeat(64),
  unit_fingerprint: 'b'.repeat(64),
};
const RUN = '99999999-9999-4999-8999-999999999993';
const FIRST = '99999999-9999-4999-8999-999999999994';
const SECOND = '99999999-9999-4999-8999-999999999995';
const EXAMPLE = new File(['Time (h),OD 600\n0,0.1\n1,0.2\n'], 'example.csv', { type: 'text/csv' });
const reading = { row: 2, time_hours: 0, ts_utc: null, value_raw: '0.1', value: 0.1 };
const STALE_REVISION: SourceProfile['revisions'][number] = {
  ...sourceProfile().revisions[0],
  state: 'approved',
  example_timezone: ZONE,
  pinned_source_count: 2,
  stale_rules: [{ channel: 'OD 600', metric_id: METRIC.id, unit_id: AU.id, stale: ['metric'] }],
};

const queued = (id: string) => ({
  ...ingestionSummary({ id: `job-${id}`, data_source_id: id, status: 'pending' }),
  run_id: RUN,
});
/** Each reprocess sent, as the source and the revision applied to it. */
const applied = () =>
  api
    .requestsTo('post', APPLY)
    .map(({ pathParams, body }) => [
      pathParams.data_source_id,
      (body as { source_profile_revision_id: string }).source_profile_revision_id,
    ]);

beforeEach(() => {
  api = stubProfileApi();
  api.on('get', routes.profile, {
    ...sourceProfile(),
    latest_approved_revision_id: REVISION_ID,
    revisions: [STALE_REVISION],
  });
  api.on('get', routes.revision, {
    ...STALE_REVISION,
    profile_id: PROFILE_ID,
    layout: LAYOUT,
    sample_order: null,
    example_source_file_id: null,
    channels: {
      'OD 600': STORED_RULE,
    },
  });
  api.on(
    'post',
    routes.preview,
    previewOf({
      series: [
        {
          channel: 'OD 600',
          column_position: 1,
          unit_symbol: null,
          record_count: 2,
          first: reading,
          last: { ...reading, row: 3, time_hours: 1, value: 0.2, value_raw: '0.2' },
          binding: {
            metric: METRIC,
            unit: AU,
            method: 'profile',
            confidence: 1,
            unit_resolution: 'resolved',
            candidates: null,
          },
          withheld: null,
          ignore_reason: null,
        },
      ],
    })
  );
  api.on('get', '/api/units', [AU]);
  api.on(
    'get',
    '/api/metrics/{code}',
    metricFixture(METRIC.code, METRIC.name, { default_unit_id: AU.id })
  );
  api.on('get', routes.pinned, {
    data_sources: [
      { id: FIRST, run_id: RUN, filename: 'reader.csv', run_name: 'Run 1' },
      { id: SECOND, run_id: RUN, filename: 'repeat.csv', run_name: 'Run 1' },
    ],
    total: 2,
    limit: 100,
    offset: 0,
  });
  api.on('post', APPLY, ({ pathParams }) => queued(pathParams.data_source_id));
});

const renderRepair = () =>
  renderApp(<SourceProfileRepairView profileId={PROFILE_ID} revisionId={REVISION_ID} />, {
    url: `${PROFILE_URL}/repair?revision=${REVISION_ID}`,
    auth: { role: 'technician' },
  });

async function openReview() {
  const user = userEvent.setup();
  await renderRepair();
  await user.upload(await screen.findByLabelText('Example file'), EXAMPLE);
  return user;
}

async function approve() {
  const user = await openReview();
  const button = await screen.findByRole('button', { name: 'Approve' });
  await waitFor(() => expect(button).toBeEnabled());
  await user.click(button);
  await screen.findByRole('button', { name: 'Reprocess 2 sources' });
  return user;
}

it('opens the stale channel with its old metric and unit under the recorded layout and zone', async () => {
  await openReview();

  expect(screen.getByRole('heading', { name: 'Review rules, revision 1' })).toBeVisible();
  expect(await screen.findByRole('button', { name: 'Metric for OD 600' })).toHaveTextContent(
    'Optical density'
  );
  await waitFor(() =>
    expect(screen.getByLabelText('Unit for OD 600')).toHaveTextContent('AU (Absorbance unit)')
  );
  const [previewed] = api.requestsTo('post', routes.preview);
  expect(previewed.pathParams).toEqual({ source_file_id: STAGED_ID });
  expect(previewed.body).toEqual({
    layout_profile: LAYOUT,
    timezone: ZONE,
    channels: { 'OD 600': RULE },
  });
});

it('proposes and approves a new revision before listing the sources pinned to the stale revision', async () => {
  await approve();

  const proposed = api.lastRequest('post', routes.propose);
  expect(proposed.pathParams).toEqual({ profile_id: PROFILE_ID });
  expect(proposed.body).toEqual({
    source_file_id: STAGED_ID,
    layout: LAYOUT,
    timezone: ZONE,
    channels: { 'OD 600': RULE },
  });
  expect(proposed.headers.get('If-Match')).toBe(`"source_profile:${PROFILE_ID}:1"`);
  expect(key(proposed)).toBeTruthy();
  const approved = api.lastRequest('post', routes.approve);
  expect(approved.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: NEXT_REVISION_ID });
  expect(approved.body).toEqual({ preview_digest: PREVIEW_DIGEST, source_file_id: STAGED_ID });
  expect(key(approved)).toBeTruthy();
  const [listed] = api.requestsTo('get', routes.pinned);
  expect(listed.pathParams).toEqual({ profile_id: PROFILE_ID, revision_id: REVISION_ID });
  expect(Object.fromEntries(listed.query)).toEqual({ limit: '100', offset: '0' });
  expect(api.requests.indexOf(listed)).toBeGreaterThan(api.requests.indexOf(approved));
  expect(screen.getByRole('heading', { name: 'Sources' })).toBeVisible();
  expect(screen.getByText('reader.csv')).toBeVisible();
  expect(screen.getByText('repeat.csv')).toBeVisible();
});

it('resumes at Sources with a newer approved revision and lets the technician review again', async () => {
  const newer = { ...STALE_REVISION, id: NEXT_REVISION_ID, revision_number: 2, stale_rules: [] };
  const otherLayout = { ...newer, id: '99999999-9999-4999-8999-999999999996', revision_number: 3 };
  api.on('get', routes.profile, {
    ...sourceProfile(),
    latest_approved_revision_id: otherLayout.id,
    revisions: [otherLayout, newer, STALE_REVISION],
  });
  api.on('get', routes.revision, ({ pathParams: { revision_id: id } }) => ({
    ...(id === otherLayout.id ? otherLayout : id === newer.id ? newer : STALE_REVISION),
    layout: id === otherLayout.id ? { ...LAYOUT, header: { find: ['Time (h)', 'pH'] } } : LAYOUT,
    profile_id: PROFILE_ID,
    channels: { 'OD 600': STORED_RULE },
    sample_order: null,
    example_source_file_id: null,
  }));

  const user = userEvent.setup();
  await renderRepair();
  const reprocess = await screen.findByRole('button', { name: 'Reprocess 2 sources' });
  const reviewAgain = screen.getByRole('button', { name: 'Review again' });
  expect(screen.queryByLabelText('Example file')).not.toBeInTheDocument();
  await user.click(reprocess);
  await waitFor(() => expect(screen.getAllByText('Queued')).toHaveLength(2));
  expect(applied()).toEqual([
    [FIRST, NEXT_REVISION_ID],
    [SECOND, NEXT_REVISION_ID],
  ]);
  await waitFor(() => expect(reviewAgain).toBeEnabled());
  await user.click(reviewAgain);
  expect(await screen.findByLabelText('Example file')).toBeVisible();
  expect(api.requestsTo('post', routes.propose)).toEqual([]);
  expect(api.requestsTo('post', routes.approve)).toEqual([]);
});

it('shows an active-job refusal and continues queuing the other source', async () => {
  api.on('post', APPLY, inTurn(refusal(409, { code: 'ingestion_already_active' }), queued(SECOND)));
  const user = await approve();
  await user.click(screen.getByRole('button', { name: 'Reprocess 2 sources' }));

  const first = within(screen.getByRole('row', { name: /reader.csv/ }));
  const second = within(screen.getByRole('row', { name: /repeat.csv/ }));
  expect(
    await first.findByText(
      'This data source already has ingestion work in progress. Wait for it to finish.'
    )
  ).toBeVisible();
  expect(await second.findByText('Queued')).toBeVisible();
  expect(applied()).toEqual([
    [FIRST, NEXT_REVISION_ID],
    [SECOND, NEXT_REVISION_ID],
  ]);
});

it('retries a lost response with that source’s key after the other source queues', async () => {
  api.on(
    'post',
    APPLY,
    inTurn(
      () => Promise.reject(new TypeError('Connection closed')),
      ({ pathParams }) => queued(pathParams.data_source_id)
    )
  );
  const user = await approve();
  await user.click(screen.getByRole('button', { name: 'Reprocess 2 sources' }));

  expect(await screen.findByText(/result could not be confirmed/i)).toBeVisible();
  await user.click(await screen.findByRole('button', { name: 'Reprocess 1 source' }));
  await waitFor(() => expect(screen.getAllByText('Queued')).toHaveLength(2));
  const keys = api.requestsTo('post', APPLY).map(key);
  expect(keys[0]).toBeTruthy();
  expect(keys[1]).not.toBe(keys[0]);
  expect(keys[2]).toBe(keys[0]);
  expect(applied().map(([id]) => id)).toEqual([FIRST, SECOND, FIRST]);
});
