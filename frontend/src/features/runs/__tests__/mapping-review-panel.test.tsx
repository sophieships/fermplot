import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import { metricMapping as mapping } from '@/__tests__/test-utils';
import type { MetricMapping } from '@/lib/api/endpoints/metric-mappings';
import {
  chooseUnit,
  confirmedGlucose,
  giveReason,
  glucoseMapping,
  keyOf,
  MAPPING,
  MAPPINGS,
  mappingPage,
  REPROCESS,
  renderMappings,
  reprocessJob,
  serveMappings,
  serveMetrics,
} from './mapping-review-fixtures';

const CONFIRM = '/api/metric-mappings/{mapping_id}/confirm';
const confirmButton = () => screen.findByRole('button', { name: 'Confirm' });

it('reports a failed mappings read and reads again on retry', async () => {
  const api = serveMappings();
  api.on('get', MAPPINGS, inTurn(refusal(500, 'Mappings are offline.'), mappingPage([mapping])));
  await renderMappings();

  expect(await screen.findByRole('alert')).toHaveTextContent('Mappings are offline.');
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

  expect(await screen.findByText('OD 600 (AU)')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('lets a technician edit mappings and tells a viewer which role it needs', async () => {
  serveMappings(mapping);
  const { unmount } = await renderMappings('technician');
  expect(await confirmButton()).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Metric for OD 600 (AU)' })).toBeEnabled();
  unmount();

  await renderMappings('viewer');
  expect(await confirmButton()).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Metric for OD 600 (AU)' })).toBeDisabled();
  expect(screen.queryByRole('combobox', { name: 'Unit for OD 600 (AU)' })).not.toBeInTheDocument();
  expect(
    screen.getByText('Reviewing metric mappings needs the technician role in this workspace.')
  ).toBeVisible();
});

describe('confirming a mapping', () => {
  it('confirms an unconfirmed mapping without reading the list again', async () => {
    const api = serveMappings(mapping);
    api.on('post', CONFIRM, { ...mapping, is_confirmed: true });
    await renderMappings();

    expect(await screen.findByText('OD 600 (AU)')).toBeInTheDocument();
    expect(screen.getByText('Fuzzy')).toBeInTheDocument();
    await userEvent.click(await confirmButton());

    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(
      'Reprocess the source to update existing data and plots.'
    );
    expect(api.lastRequest('post', CONFIRM).pathParams.mapping_id).toBe(mapping.id);
    expect(api.requestsTo('get', MAPPINGS)).toHaveLength(1);
  });

  it('retries a lost confirmation with its key and sends a new key after a refusal', async () => {
    const api = serveMappings(mapping);
    api.on(
      'post',
      CONFIRM,
      inTurn(refusal(503, 'Service Unavailable'), refusal(422, { code: 'mapping_unresolved' }), {
        ...mapping,
        is_confirmed: true,
      })
    );
    await renderMappings();

    await userEvent.click(await confirmButton());
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The result could not be confirmed.'
    );
    await userEvent.click(await confirmButton());
    expect(
      await screen.findByText('Assign a metric to this column before confirming it.')
    ).toHaveRole('alert');
    await userEvent.click(await confirmButton());

    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    const keys = api
      .requestsTo('post', CONFIRM)
      .map(({ headers }) => headers.get('Idempotency-Key'));
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });
});

describe('assigning a metric', () => {
  it('assigns a metric to an unresolved, unstored column', async () => {
    const unresolved: MetricMapping = {
      ...mapping,
      current_metric: null,
      unit: null,
      source_data_context: { ...mapping.source_data_context, raw_count: null },
    };
    const api = serveMappings(unresolved);
    api.on('patch', MAPPING, {
      ...unresolved,
      current_metric: mapping.current_metric,
      resolution_method: 'manual',
    });
    await renderMappings();

    expect(await screen.findByText('Needs mapping')).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '—' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Metric for OD 600 (AU)' }));
    await userEvent.click(await screen.findByRole('option', { name: /^Glucose/ }));

    expect(await confirmButton()).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Confirm it, then reprocess the source');
    const { pathParams, body, headers } = api.lastRequest('patch', MAPPING);
    expect(headers.get('Idempotency-Key')).toMatch(/^ui-/);
    expect(pathParams.mapping_id).toBe(unresolved.id);
    expect(body).toEqual({ measurement_type_code: 'glucose' });
  });

  it('says the catalogue is empty when the server has no metric to offer', async () => {
    serveMetrics(serveMappings(mapping), []);
    await renderMappings();

    await userEvent.click(await screen.findByRole('button', { name: 'Metric for OD 600 (AU)' }));
    expect(await screen.findByText('No metrics in the catalog.')).toBeInTheDocument();
  });
});

describe('a run with 101 mappings', () => {
  const rows = Array.from({ length: 101 }, (_, index) => ({
    ...mapping,
    id: `bbbbbbbb-bbbb-bbbb-bbbb-${String(index + 1).padStart(12, '0')}`,
    original_column: `Column ${index + 1}`,
  }));
  const pageAt = (query: URLSearchParams) =>
    mappingPage(rows, Number(query.get('offset')), Number(query.get('limit')));

  it('pages the mappings and confirms the one on page 2', async () => {
    const api = serveMappings();
    api.on('get', MAPPINGS, ({ query }) => pageAt(query));
    api.on('post', CONFIRM, { ...rows[100], is_confirmed: true });
    await renderMappings();

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Next/ }));
    expect(await screen.findByText('Column 101')).toBeInTheDocument();
    expect(screen.getByText('Page 2 of 2')).toBeInTheDocument();
    await userEvent.click(await confirmButton());

    expect(await screen.findByText('Confirmed')).toBeInTheDocument();
    expect(api.lastRequest('post', CONFIRM).pathParams.mapping_id).toBe(rows[100].id);
  });

  it('keeps the page last asked for when an earlier page answers late', async () => {
    const pageTwo = deferredReply<ReturnType<typeof pageAt>>();
    const api = serveMappings();
    api.on('get', MAPPINGS, ({ query }) =>
      query.get('offset') === '100' ? pageTwo.promise : pageAt(query)
    );
    await renderMappings();

    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: /Next/ }));
    await userEvent.click(screen.getByRole('button', { name: /Previous/ }));
    expect(await screen.findByText('Column 100')).toBeInTheDocument();
    await act(async () => pageTwo.resolve(mappingPage(rows, 100)));

    expect(screen.getByText('Page 1 of 2')).toBeInTheDocument();
    expect(screen.getByText('Column 1')).toBeInTheDocument();
    expect(screen.queryByText('Column 101')).not.toBeInTheDocument();
  });
});

describe('profile-bound mappings', () => {
  const plateReader = {
    id: '77777777-7777-7777-7777-777777777777',
    name: 'Plate reader',
    revision: { id: '88888888-8888-8888-8888-888888888888', revision_number: 2 },
  };
  const glucose = {
    ...mapping,
    id: 'bbbbbbbb-bbbb-bbbb-bbbb-000000000001',
    original_column: 'GLC',
    current_metric: { ...mapping.current_metric, code: 'glucose', display_name: 'Glucose' },
    resolution_method: 'profile',
    confidence: 100,
    source_profile: plateReader,
  } satisfies MetricMapping;
  const setpoint: MetricMapping = {
    ...glucose,
    id: 'bbbbbbbb-bbbb-bbbb-bbbb-000000000002',
    original_column: 'Temp SP',
    current_metric: null,
    unit: null,
    unit_resolution: 'absent',
  };
  const row = (column: string) =>
    within(screen.getByRole('row', { name: new RegExp(`^${column}`) }));

  it('names the profile revision instead of Confirm and still offers Confirm on a resolver mapping', async () => {
    serveMappings(glucose, setpoint, mapping);
    await renderMappings();

    expect(await screen.findByText('GLC')).toBeInTheDocument();
    for (const column of ['GLC', 'Temp SP'])
      expect(row(column).getByText('From Plate reader, revision 2')).toBeInTheDocument();
    expect(screen.queryByText('Needs mapping')).not.toBeInTheDocument();
    expect(row('OD 600').getByRole('button', { name: 'Confirm' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Confirm' })).toHaveLength(1);
  });

  it('offers no Confirm on a profile mapping whose newer rule waits for a reprocess', async () => {
    serveMappings({ ...glucose, source_profile: null });
    await renderMappings();

    expect(await screen.findByText('GLC')).toBeInTheDocument();
    expect(screen.queryByText(/^From /)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Confirm' })).not.toBeInTheDocument();
  });

  it('keeps the metric and unit pickers and pins the mapping when its metric changes', async () => {
    const api = serveMappings(glucose);
    api.on('patch', MAPPING, {
      ...glucose,
      current_metric: mapping.current_metric,
      resolution_method: 'manual',
      source_profile: null,
    });
    await renderMappings();

    expect(await screen.findByRole('combobox', { name: 'Unit for GLC' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Metric for GLC' }));
    await userEvent.click(await screen.findByRole('option', { name: /^OD 600/ }));

    expect(await confirmButton()).toBeInTheDocument();
    expect(screen.queryByText('From Plate reader, revision 2')).not.toBeInTheDocument();
    expect(api.lastRequest('patch', MAPPING).body).toEqual({ measurement_type_code: 'od_600' });
  });
});

describe('reprocess after a lost reply', () => {
  const lost = refusal(503, 'Service Unavailable');
  const lactate = { ...glucoseMapping, id: 'lactate', original_column: 'LAC' };
  const rowOf = (column: string) =>
    within(screen.getByRole('row', { name: new RegExp(`^${column} `) }));

  let api: ApiFetchStub;
  beforeEach(() => {
    api = serveMappings(glucoseMapping, lactate);
    api.on('patch', MAPPING, ({ pathParams }) =>
      pathParams.mapping_id === lactate.id
        ? { ...confirmedGlucose, id: lactate.id, original_column: 'LAC' }
        : confirmedGlucose
    );
  });

  async function confirmUnit(column: string) {
    await chooseUnit(/^mg\/L/, column);
    await userEvent.click(rowOf(column).getByRole('button', { name: 'Confirm and reprocess' }));
    await giveReason();
  }

  async function retry(column: string) {
    await userEvent.click(await rowOf(column).findByRole('button', { name: 'Retry reprocess' }));
    await giveReason();
  }

  const sentKeys = () => api.requestsTo('post', REPROCESS).map(keyOf);

  it('gives another mapping of the source its own job and keeps the key of the lost one', async () => {
    api.on('post', REPROCESS, inTurn(lost, { ...reprocessJob, id: 'job-2' }, reprocessJob));
    await renderMappings();
    await confirmUnit('GLC');
    expect(await rowOf('GLC').findByRole('alert')).toHaveTextContent('could not be confirmed');

    await confirmUnit('LAC');
    expect(await screen.findByRole('status')).toHaveTextContent('LAC confirmed.');
    await retry('GLC');
    expect(await screen.findByRole('status')).toHaveTextContent('GLC confirmed.');

    const [first, other, retried] = sentKeys();
    expect(other).not.toBe(first);
    expect(retried).toBe(first);
  });

  it('keeps the key of each mapping when both replies are lost', async () => {
    api.on('post', REPROCESS, inTurn(lost, lost, reprocessJob));
    await renderMappings();
    await confirmUnit('GLC');
    await rowOf('GLC').findByRole('alert');
    await confirmUnit('LAC');
    await rowOf('LAC').findByRole('alert');
    expect(rowOf('GLC').getByRole('alert')).toBeInTheDocument();

    await retry('GLC');
    await screen.findByRole('status');
    await retry('LAC');
    await waitFor(() => expect(sentKeys()).toHaveLength(4));

    const [glucoseKey, lactateKey, ...retried] = sentKeys();
    expect(lactateKey).not.toBe(glucoseKey);
    expect(retried).toEqual([glucoseKey, lactateKey]);
  });

  it('starts a new job for each metric change after the lost reply', async () => {
    api.on('post', REPROCESS, inTurn(lost, { ...reprocessJob, status: 'completed' as const }));
    await renderMappings();
    await confirmUnit('GLC');
    await rowOf('GLC').findByRole('alert');

    api.on('patch', MAPPING, {
      ...confirmedGlucose,
      current_metric: { ...mapping.current_metric, id: 'other-metric' },
    });
    await userEvent.click(rowOf('GLC').getByRole('button', { name: 'Metric for GLC' }));
    await userEvent.click(await screen.findByRole('option', { name: /OD 600/ }));
    await screen.findByText(/^GLC mapped to/);
    await retry('GLC');
    await screen.findByText(/^GLC confirmed\./);

    api.on('patch', MAPPING, confirmedGlucose);
    await confirmUnit('GLC');
    await waitFor(() => expect(sentKeys()).toHaveLength(3));

    expect(new Set(sentKeys()).size).toBe(3);
  });

  it.each([
    ['completed', 'GLC confirmed. Source reprocessed.'],
    ['superseded', 'GLC confirmed. A newer reprocess replaced this one.'],
  ] as const)('reports a replayed %s job as finished', async (status, text) => {
    api.on('post', REPROCESS, inTurn(lost, { ...reprocessJob, status }));
    await renderMappings();
    await confirmUnit('GLC');
    await retry('GLC');

    expect(await screen.findByRole('status')).toHaveTextContent(text);
    expect(screen.queryByRole('button', { name: 'Retry reprocess' })).not.toBeInTheDocument();
  });

  it.each([
    ['failed', 'Reprocessing failed.'],
    ['dead_letter', 'Reprocessing stopped after a failure and will not restart by itself.'],
  ] as const)('reports a replayed %s job and retries it as a new job', async (status, text) => {
    api.on('post', REPROCESS, inTurn(lost, { ...reprocessJob, status }, reprocessJob));
    await renderMappings();
    await confirmUnit('GLC');
    await retry('GLC');

    expect(await screen.findByText(text)).toHaveRole('alert');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();

    await retry('GLC');
    expect(await screen.findByRole('status')).toHaveTextContent('Reprocessing the source.');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const [first, replayed, fresh] = sentKeys();
    expect(replayed).toBe(first);
    expect(fresh).not.toBe(first);
  });
});

it('lets a technician decline all suggestions for an unbound channel', async () => {
  const question: MetricMapping = {
    ...mapping,
    current_metric: null,
    resolution_method: 'unresolved',
    candidates: [
      { code: 'glucose', display_name: 'Glucose', measurement_type_id: null, is_reviewed: null },
    ],
  };
  const api = serveMappings(question);
  api.on('patch', MAPPING, {
    ...question,
    candidates: [],
    is_confirmed: true,
    resolution_method: 'manual',
  });
  await renderMappings();
  expect(await screen.findByRole('button', { name: 'Glucose' })).toBeEnabled();
  await userEvent.click(screen.getByRole('button', { name: 'None of these' }));
  expect(await screen.findByText('Left out')).toBeVisible();
  expect(api.lastRequest('patch', MAPPING).body).toEqual({ dismiss: true });
});
