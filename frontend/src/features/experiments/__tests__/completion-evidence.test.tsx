import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import type {
  CompletionScalarPin,
  CompletionSnapshotDetail,
} from '@/lib/api/endpoints/experiment-actions';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { APIError } from '@/lib/api/errors';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { ExperimentCompletions } from '../components/experiment-completions';
import { ids, run, study } from './study-results-fixtures';

vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: {
        snapshots: vi.fn(),
        snapshot: vi.fn(),
        export: vi.fn(),
        exportCsv: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: { exportMatrix: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'person:workspace', isSwitching: false }),
}));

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

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(experimentActionsAPI.snapshots).mockResolvedValue({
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
  vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(prepared());
});

describe('Frozen completion evidence', () => {
  it('states that responses were unavailable instead of showing an empty matrix', async () => {
    vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(unavailable);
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
    vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(prepared([pin()], 60));
    const user = await open();
    const pins = await screen.findByRole('table', {
      name: 'Scalar executions pinned at completion',
    });
    expect(within(pins).getByRole('row', { name: /Run A/ })).toHaveTextContent(ids.analysisRun);
    expect(within(pins).getByRole('row', { name: /Run A/ })).toHaveTextContent('Peak titer');
    expect(vi.mocked(experimentActionsAPI.snapshot).mock.calls[0][2]).toBe(0);
    await user.click(screen.getByRole('button', { name: 'Next pins' }));
    await waitFor(() =>
      expect(vi.mocked(experimentActionsAPI.snapshot).mock.calls.at(-1)![2]).toBe(50)
    );
  });

  it('says nothing was pinned when the frozen matrix published no execution', async () => {
    vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(prepared([]));
    await open();
    expect(
      await screen.findByText('No response result had a published execution to pin at completion.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Next pins' })).toBeNull();
  });

  it('exports this milestone rather than the current matrix', async () => {
    vi.mocked(studyResultsAPI.exportMatrix).mockResolvedValue({
      blob: new Blob(['run,value\n'], { type: 'text/csv' }),
      filename: 'completion.csv',
    });
    const user = await open();
    await user.selectOptions(await screen.findByLabelText('Frozen matrix export format'), 'json');
    await user.click(
      screen.getByRole('button', { name: 'Export the matrix frozen at completion' })
    );
    await screen.findByText('Downloaded the matrix frozen at completion.');
    expect(vi.mocked(studyResultsAPI.exportMatrix).mock.calls[0][1]).toEqual({
      completion_snapshot_id: snapshotId,
      format: 'json',
    });
  });

  it('reads a version 1 export refusal verbatim as an expected outcome', async () => {
    vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(unavailable);
    vi.mocked(studyResultsAPI.exportMatrix).mockRejectedValue(
      new APIError(409, 'Conflict', { detail: { code: 'completion_responses_unavailable' } })
    );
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
