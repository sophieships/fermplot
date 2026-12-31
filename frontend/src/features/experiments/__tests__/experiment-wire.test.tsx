import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { assert, beforeEach, expect, it, vi } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { jsonResponse } from '@/__tests__/json-response';
import {
  type CompletionSnapshotDetail,
  experimentActionsAPI,
} from '@/lib/api/endpoints/experiment-actions';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { ValidationError } from '@/lib/api/errors';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { CompletionEvidence } from '../components/experiment-completions';
import { ExperimentDesignExport } from '../components/experiment-design-export';
import { ExperimentDuplicate } from '../components/experiment-duplicate';
import { readStudyUnitSelection } from '../hooks/use-study-unit-selection';
import {
  command,
  plannedUnit,
  recordDownloads,
  renderStudy,
  serveCapabilities,
  studyEtag,
  versioned,
} from './api-fixtures';
import { study } from './study-results-fixtures';

const STUDY = '/api/experiments/{experiment_id}';
const DUPLICATE = '/api/experiments/{experiment_id}/duplicate';
const UNITS = '/api/experiments/{experiment_id}/design-units';
const EXPORT = '/api/experiments/{experiment_id}/export';
const SNAPSHOT = '/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}';
const id = 'ffffffff-1111-4222-8333-444444444444';
const otherId = 'eeeeeeee-1111-4222-8333-444444444444';
const experiment = experimentFixture({
  id,
  name: 'Feed study',
  experiment_type: 'optimization',
});
const receipt: ExperimentReceipt = {
  receipt_id: id,
  operation: 'experiment.duplicate',
  idempotency_key: 'test-key',
  status_code: 201,
  committed_at: experiment.created_at,
  result: { kind: 'experiment', id: otherId, record_revision: '1', context_revision: '1' },
};
const snapshot: CompletionSnapshotDetail = {
  id,
  experiment_id: id,
  record_revision: '2',
  context_revision: '1',
  conclusion: 'Feed conditions were documented.',
  change_id: id,
  receipt_id: id,
  actor: 'Scientist',
  actor_principal_id: id,
  reason: 'Response definitions are not yet available.',
  digest: 'a'.repeat(64),
  created_at: experiment.created_at,
  response_manifest: {
    schema_version: 3,
    availability: 'prepared',
    acknowledge_incomplete: true,
    incomplete_reasons: ['no_response_definitions'],
    matrix: PreparedStudySchema.parse(study({ responses: [], rows: [] })),
    effects: [],
  },
  effects_captures: [],
  scalar_pins: { pins: [], total: 0, limit: 50, offset: 0 },
  context: {
    schema_version: 1,
    catalogue_epoch: '1',
    experiment: {
      id,
      name: 'Name retained at completion',
      record_revision: '2',
      context_revision: '1',
    },
    design_units: [
      {
        ...plannedUnit(),
        sample_role: 'unclassified',
        design_role: 'unspecified',
        replicate_kind: 'unspecified',
      },
    ],
    conditions: [
      {
        id,
        unit_id: id,
        factor_id: id,
        factor_version_id: id,
        kind: 'planned',
        value_numeric: '9007199254740993.123456789012345678',
        value_categorical: null,
      },
    ],
    factors: [],
    factor_versions: [
      {
        id,
        factor_id: id,
        name: 'Pinned feed concentration',
        version: 1,
        unit_id: null,
        dimensionless: true,
      },
    ],
    catalogue_units: [],
    runs: [],
  },
};
const manifest = {
  schema_version: 1 as const,
  representation: 'experiment_design' as const,
  source: {
    kind: 'completion_snapshot' as const,
    experiment_id: id,
    record_revision: '2',
    context_revision: '1',
    completion_snapshot_id: id,
  },
  selection: {
    mode: 'page' as const,
    unit_ids: [id],
    total_units: 205,
    selected_units: 50,
    limit: 50,
    offset: 0,
    has_more: true,
    include_retired: false,
  },
  context: snapshot.context,
  response_manifest: snapshot.response_manifest,
  completion: { id },
};

let api: ApiFetchStub;
const serveUnits = (...units: ReturnType<typeof plannedUnit>[]) =>
  api.on('get', UNITS, () => versioned({ units, total: units.length, limit: 200, offset: 0 }));

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', STUDY, experiment);
  serveUnits(plannedUnit());
  api.on('get', '/api/experiments/owners', { owners: [], total: 0, limit: 20, offset: 0 });
  api.on('post', DUPLICATE, receipt);
});

it('names what a follow-up copies and what stays with the source', async () => {
  await renderStudy(<ExperimentDuplicate experiment={experiment} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  const scope = screen.getByTestId('follow-up-scope');
  expect(scope).toHaveTextContent(
    'planned units, their placements, factors and planned conditions are copied under new ids'
  );
  expect(scope).toHaveTextContent(
    'observations, response definitions, completion history and conclusions are not copied'
  );
});

it('duplicates planned units only after explicit legacy role classification and reference choice', async () => {
  const { router } = await renderStudy(<ExperimentDuplicate experiment={experiment} />, {
    url: `/experiments/${id}`,
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');
  await user.selectOptions(await screen.findByLabelText('Feed slot'), 'control');
  await user.click(screen.getByRole('button', { name: 'Create planned follow-up' }));
  await waitFor(() => expect(api.requestsTo('post', DUPLICATE)).toHaveLength(1));
  expect(command(api.lastRequest('post', DUPLICATE))).toEqual({
    path: `/api/experiments/${id}/duplicate`,
    key: expect.stringMatching(/^ui-/),
    body: {
      name: 'Next feed study',
      experiment_type: 'optimization',
      unit_ids: null,
      sample_role_overrides: { [id]: 'control' },
      copy_references: false,
      owner_membership_id: null,
    },
    revision: studyEtag('1'),
  });
  await waitFor(() => expect(router.state.location.href).toBe(`/experiments/${otherId}`));
  expect(router.history.length).toBe(2);
});

it('loads all chosen units in bounded pages without accepting a mixed-revision selection', async () => {
  api.on('get', UNITS, ({ query }) => {
    const offset = Number(query.get('offset'));
    const units = Array.from({ length: offset === 0 ? 200 : 1 }, () => plannedUnit());
    return versioned({ units, total: 201, limit: 200, offset }, offset === 0 ? '1' : '2');
  });
  await expect(readStudyUnitSelection(id, null, new AbortController().signal)).rejects.toThrow(
    'changed'
  );
  expect(api.requestsTo('get', UNITS).map(({ query }) => query.get('offset'))).toEqual([
    '0',
    '200',
  ]);
});

it('downloads the current design even when responses are unavailable', async () => {
  const current = {
    ...manifest,
    source: { ...manifest.source, kind: 'current' as const, completion_snapshot_id: null },
    response_manifest: { schema_version: 1, availability: 'responses_unavailable', responses: [] },
    completion: null,
  };
  api.on('get', EXPORT, () => jsonResponse(current));
  const { blobs } = recordDownloads();
  await renderStudy(<ExperimentDesignExport experimentId={id} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export design' }));
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));
  await waitFor(() => expect(blobs).toHaveLength(1));
  const [blob] = blobs;
  assert(blob instanceof Blob);
  expect(JSON.parse(await blob.text())).toEqual(current);
});

it('exports an explicit historical source and exposes bounded selection metadata', async () => {
  api.on('get', EXPORT, () => manifest);
  const { names } = recordDownloads();
  await renderStudy(<ExperimentDesignExport experimentId={id} snapshot={snapshot} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export retained design' }));
  expect(screen.getByText(/Downloads up to 50 units/)).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));
  await waitFor(() => expect(names).toHaveLength(1));
  expect(Object.fromEntries(api.lastRequest('get', EXPORT).query)).toEqual({
    completion_snapshot_id: id,
    include_retired: 'false',
    limit: '50',
    offset: '0',
    format: 'json',
  });
  expect(await screen.findByText(/Downloaded 50 of 205 units/)).toHaveTextContent(
    'More units remain outside this selection'
  );
});

it('shows completion names and exact pinned condition decimals from retained evidence', async () => {
  await renderStudy(
    <CompletionEvidence
      snapshot={snapshot}
      pinsLoading={false}
      onPinOffsetChange={vi.fn()}
      onDenied={vi.fn()}
    />
  );
  expect(screen.getByText(/Design retained as Name retained at completion/)).toBeInTheDocument();
  expect(screen.getByText('Pinned feed concentration')).toBeInTheDocument();
  expect(screen.getByText('9007199254740993.123456789012345678')).toBeInTheDocument();
  expect(api.requestsTo('get', STUDY)).toHaveLength(0);
});

it('confirms an unfamiliar duplicate receipt and sends one write after a second click', async () => {
  serveUnits();
  api.on('post', DUPLICATE, {
    ...receipt,
    result: { ...receipt.result, kind: 'experiment_follow_up' },
  });
  const { router } = await renderStudy(<ExperimentDuplicate experiment={experiment} />, {
    url: `/experiments/${id}`,
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
  await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');
  const submit = screen.getByRole('button', { name: 'Create planned follow-up' });
  await waitFor(() => expect(submit).toBeEnabled());
  await user.click(submit);
  expect(
    await screen.findByText('The action was saved. Open the experiment list to see the result.')
  ).toBeInTheDocument();
  expect(submit).toBeDisabled();
  await user.click(submit);

  expect(api.requestsTo('post', DUPLICATE)).toHaveLength(1);
  expect(router.state.location.href).toBe(`/experiments/${id}`);
});

it.each(['__proto__', 'reference'])(
  'blocks follow-up creation for source sample role %s',
  async (sampleRole) => {
    serveUnits(plannedUnit({ label: 'Vessel A', sample_role: sampleRole }));
    await renderStudy(<ExperimentDuplicate experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
    await user.type(screen.getByLabelText('Follow-up name'), 'Next feed study');

    expect(await screen.findByText('Vessel A has an unknown sample role.')).toBeVisible();
    const submit = screen.getByRole('button', { name: 'Create planned follow-up' });
    expect(submit).toBeDisabled();
    await user.click(submit);
    expect(api.requestsTo('post', DUPLICATE)).toHaveLength(0);
  }
);

it.each(['__proto__', 'reference'])(
  'labels source sample role %s as unknown when choosing units explicitly',
  async (sampleRole) => {
    serveUnits(plannedUnit({ label: 'Vessel A', sample_role: sampleRole }));
    await renderStudy(<ExperimentDuplicate experiment={experiment} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: 'Create follow-up' }));
    await user.click(screen.getByRole('radio', { name: 'Choose units explicitly' }));

    const picker = await screen.findByRole('region', { name: 'Select planned units' });
    expect(await within(picker).findByText('Order 1 · Unknown role')).toBeVisible();
  }
);

it.each([
  ['an empty 200 response', () => new Response(null, { status: 200 })],
  ['an empty 204 response', () => new Response(null, { status: 204 })],
  [
    'an unsupported design document version',
    () => jsonResponse({ ...manifest, schema_version: 2 }),
  ],
])('refuses %s to an export before starting a download', async (_name, reply) => {
  api.on('get', EXPORT, reply);
  await expect(
    experimentActionsAPI.export(id, { include_retired: false, limit: 50, offset: 0 })
  ).rejects.toBeInstanceOf(ValidationError);

  const { names } = recordDownloads();
  await renderStudy(<ExperimentDesignExport experimentId={id} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export design' }));
  const download = screen.getByRole('button', { name: 'Download JSON' });
  await user.click(download);
  expect(
    await screen.findByText(
      'Could not download the selected design. Review your selection and try again.'
    )
  ).toBeVisible();
  expect(download).toBeEnabled();
  expect(names).toEqual([]);
});

it.each([200, 204])('refuses an empty %i completion snapshot', async (status) => {
  api.on('get', SNAPSHOT, () => new Response(null, { status }));
  await expect(experimentActionsAPI.snapshot(id, id, 0)).rejects.toMatchObject({
    name: 'ValidationError',
    message: 'Response validation failed',
    errors: { issues: [expect.objectContaining({ path: [] })] },
  });
});

it('downloads only the portable design document fields', async () => {
  api.on('get', EXPORT, () => ({
    ...manifest,
    unexpected_root: true,
    source: { ...manifest.source, unexpected_source: true },
    selection: { ...manifest.selection, unexpected_selection: true },
  }));
  const { blobs } = recordDownloads();
  await renderStudy(<ExperimentDesignExport experimentId={id} />);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Export design' }));
  await user.click(screen.getByRole('button', { name: 'Download JSON' }));

  await waitFor(() => expect(blobs).toHaveLength(1));
  const [blob] = blobs;
  assert(blob instanceof Blob);
  const doc: typeof manifest = JSON.parse(await blob.text());
  expect(Object.keys(doc).sort()).toEqual([
    'completion',
    'context',
    'representation',
    'response_manifest',
    'schema_version',
    'selection',
    'source',
  ]);
  expect(Object.keys(doc.source).sort()).toEqual([
    'completion_snapshot_id',
    'context_revision',
    'experiment_id',
    'kind',
    'record_revision',
  ]);
  expect(Object.keys(doc.selection).sort()).toEqual([
    'has_more',
    'include_retired',
    'limit',
    'mode',
    'offset',
    'selected_units',
    'total_units',
    'unit_ids',
  ]);
});
