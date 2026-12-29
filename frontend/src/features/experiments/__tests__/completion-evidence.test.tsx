import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { jsonResponse } from '@/__tests__/json-response';
import { renderWithProviders } from '@/__tests__/test-utils';
import type {
  CompletionScalarPin,
  CompletionSnapshotDetail,
} from '@/lib/api/endpoints/experiment-actions';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { ExperimentActivity } from '../components/experiment-activity';
import { ExperimentCompletions } from '../components/experiment-completions';
import { recordDownloads } from './api-fixtures';
import { ids, run, study } from './study-results-fixtures';

const SNAPSHOT = '/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}';
const EXPORT = '/api/experiments/{experiment_id}/export';
const snapshotId = ids.experiment;

const context: CompletionSnapshotDetail['context'] = {
  schema_version: 1,
  catalogue_epoch: '3',
  experiment: {
    id: ids.experiment,
    name: 'Name retained at completion',
    record_revision: '7',
    context_revision: '3',
  },
  design_units: [],
  conditions: [],
  factors: [],
  factor_versions: [],
  catalogue_units: [],
  runs: [],
};

function pin(overrides: Partial<CompletionScalarPin> = {}): CompletionScalarPin {
  return {
    snapshot_id: snapshotId,
    response_id: ids.response,
    run_id: ids.run,
    spec_version_id: ids.specVersion,
    analysis_run_id: ids.analysisRun,
    analysis_result_id: ids.analysisResult,
    input_manifest_id: ids.manifest,
    ...overrides,
  };
}

function snapshot(
  manifest: CompletionSnapshotDetail['response_manifest'],
  pins: CompletionSnapshotDetail['scalar_pins']
): CompletionSnapshotDetail {
  return {
    id: snapshotId,
    experiment_id: ids.experiment,
    record_revision: '7',
    context_revision: '3',
    conclusion: 'The feed rate held.',
    change_id: snapshotId,
    receipt_id: snapshotId,
    actor: 'Scientist',
    actor_principal_id: snapshotId,
    reason: null,
    digest: 'a'.repeat(64),
    created_at: '2026-09-05T00:00:00Z',
    context,
    response_manifest: manifest,
    effects_captures: [],
    scalar_pins: pins,
  };
}

const unavailable = snapshot(
  { schema_version: 1, availability: 'responses_unavailable', responses: [] },
  { pins: [], total: 0, limit: 50, offset: 0 }
);

function prepared(pins: CompletionScalarPin[] = [pin()], total = pins.length) {
  return snapshot(
    {
      schema_version: 3,
      availability: 'prepared',
      acknowledge_incomplete: true,
      incomplete_reasons: ['unexecuted_units', 'non_value_response'],
      matrix: PreparedStudySchema.parse(study({ rows: [run()] })),
      effects: [{ response_id: ids.response, capture_id: null, refusal: 'effects_unavailable' }],
    },
    { pins, total, limit: 50, offset: 0 }
  );
}

async function open() {
  const user = userEvent.setup();
  await renderWithProviders(<ExperimentCompletions experimentId={ids.experiment} />);
  await user.click(await screen.findByRole('button', { name: 'View retained evidence' }));
  return user;
}

let api: ApiFetchStub;
const serve = (read: CompletionSnapshotDetail) => api.on('get', SNAPSHOT, () => jsonResponse(read));

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/experiments/{experiment_id}/completion-snapshots', {
    snapshots: [
      {
        id: snapshotId,
        experiment_id: ids.experiment,
        record_revision: '7',
        context_revision: '3',
        conclusion: 'The feed rate held.',
        change_id: snapshotId,
        receipt_id: snapshotId,
        actor: 'Scientist',
        actor_principal_id: snapshotId,
        reason: null,
        digest: 'a'.repeat(64),
        created_at: '2026-09-05T00:00:00Z',
      },
    ],
    total: 1,
    limit: 20,
    offset: 0,
  });
  serve(prepared());
});

describe('Frozen completion evidence', () => {
  it('states that responses were unavailable instead of showing an empty matrix', async () => {
    serve(unavailable);
    await open();
    expect(
      await screen.findByText(/This milestone froze no response matrix and no scalar evidence/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('region', { name: 'Response results frozen at completion' })
    ).toBeNull();
    expect(screen.queryByRole('table', { name: /pinned at completion/ })).toBeNull();
  });

  it('renders the acknowledged reasons and the frozen matrix without live controls', async () => {
    await open();
    expect(
      await screen.findByText(/acknowledged incomplete response evidence/)
    ).toBeInTheDocument();
    expect(screen.getByText('planned units were never executed')).toBeInTheDocument();
    expect(screen.getByText('a response produced no numeric value')).toBeInTheDocument();
    const frozen = screen.getByRole('region', { name: 'Response results frozen at completion' });
    expect(within(frozen).getByRole('row', { name: /Run A/ })).toHaveTextContent('13.5 frozen g/L');
    expect(within(frozen).queryByRole('checkbox')).toBeNull();
    expect(within(frozen).queryByRole('button', { name: /Sort by/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Recompute/ })).toBeNull();
  });

  it('names the pinned execution identities and pages them at the server page size', async () => {
    serve(prepared([pin()], 60));
    const user = await open();
    const pins = await screen.findByRole('table', {
      name: 'Scalar executions pinned at completion',
    });
    expect(within(pins).getByRole('row', { name: /Run A/ })).toHaveTextContent(ids.analysisRun);
    expect(within(pins).getByRole('row', { name: /Run A/ })).toHaveTextContent('Peak titer');
    const pinOffset = () => api.lastRequest('get', SNAPSHOT).query.get('pin_offset');
    expect(pinOffset()).toBe('0');
    await user.click(screen.getByRole('button', { name: 'Next pins' }));
    await waitFor(() => expect(pinOffset()).toBe('50'));
  });

  it('says nothing was pinned when the frozen matrix published no execution', async () => {
    serve(prepared([]));
    await open();
    expect(
      await screen.findByText('No response result had a published execution to pin at completion.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Next pins' })).toBeNull();
  });

  it('exports this milestone rather than the current matrix', async () => {
    const { names } = recordDownloads();
    api.on('get', EXPORT, () => new Response('{}'));
    const user = await open();
    await user.selectOptions(await screen.findByLabelText('Frozen matrix export format'), 'json');
    await user.click(
      screen.getByRole('button', { name: 'Export the matrix frozen at completion' })
    );
    await screen.findByText('Downloaded the matrix frozen at completion.');
    expect(names).toHaveLength(1);
    expect(Object.fromEntries(api.lastRequest('get', EXPORT).query)).toEqual({
      representation: 'matrix',
      completion_snapshot_id: snapshotId,
      format: 'json',
    });
  });

  it('reads a version 1 export refusal verbatim as an expected outcome', async () => {
    serve(unavailable);
    api.on('get', EXPORT, refusal(409, { code: 'completion_responses_unavailable' }));
    const user = await open();
    expect(await screen.findByText(/so this export is refused/)).toBeInTheDocument();
    await user.click(
      screen.getByRole('button', { name: 'Export the matrix frozen at completion' })
    );
    expect(
      await screen.findByText(
        'The server refused this export: 409 completion_responses_unavailable'
      )
    ).toBeInTheDocument();
  });
});

it('labels recorded design and assignment fields in words', async () => {
  stubApiFetch().on('get', '/api/experiments/{experiment_id}/activity', {
    changes: [
      {
        id: '11111111-2222-4333-8444-555555555555',
        sequence: '1',
        operation: 'experiment.units.edit',
        actor: 'Ana',
        actor_principal_id: null,
        reason: null,
        request_id: null,
        receipt_id: null,
        delegated_credential_name: null,
        record_revision: '1',
        context_revision: '1',
        changed_fields: ['units', 'bindings'],
        before: {
          units: { 'unit-key': { name: 'Unit 1', ph_setpoint: 6.8, unit_id: 'old-unit' } },
          bindings: {},
        },
        after: {
          units: { 'unit-key': { name: 'Unit 1', ph_setpoint: 7.1, unit_id: 'new-unit' } },
          bindings: { 'run-1': { experiment_id: 'experiment-1' } },
        },
        digest: 'd'.repeat(64),
        created_at: '2026-08-03T09:00:00Z',
      },
    ],
    total: 1,
    limit: 20,
    offset: 0,
  });
  await renderWithProviders(<ExperimentActivity experimentId="experiment-1" />);

  expect(await screen.findByText(/^pH setpoint:/)).toBeInTheDocument();
  expect(screen.getByText(/^Unit ID: old-unit/)).toBeInTheDocument();
  expect(screen.getByText(/^Experiment ID: Not set/)).toBeInTheDocument();
});

it('marks the change a delegated credential made with its name', async () => {
  const change = {
    sequence: '1',
    actor: 'Ana',
    actor_principal_id: null,
    reason: null,
    request_id: null,
    receipt_id: null,
    record_revision: '1',
    context_revision: '1',
    changed_fields: ['name'],
    before: { name: 'Feed screen' },
    after: { name: 'Reviewed screen' },
    digest: 'd'.repeat(64),
    created_at: '2026-08-03T09:00:00Z',
  };
  stubApiFetch().on('get', '/api/experiments/{experiment_id}/activity', {
    changes: [
      {
        ...change,
        id: '11111111-2222-4333-8444-555555555551',
        operation: 'experiment.update',
        delegated_credential_name: null,
      },
      {
        ...change,
        id: '11111111-2222-4333-8444-555555555552',
        operation: 'experiment.create',
        delegated_credential_name: 'planning agent',
      },
    ],
    total: 2,
    limit: 20,
    offset: 0,
  });
  await renderWithProviders(<ExperimentActivity experimentId="experiment-1" />);

  const [reviewed, drafted] = await screen.findAllByRole('listitem');
  expect(within(drafted).getByText('Agent credential: planning agent')).toBeInTheDocument();
  expect(within(reviewed).queryByText(/Agent credential/)).not.toBeInTheDocument();
});
