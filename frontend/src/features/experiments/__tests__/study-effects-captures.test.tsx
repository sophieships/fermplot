import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createReceipt, kindsRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { analysisChoicesAPI } from '@/lib/api/endpoints/analysis-choices';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import {
  type CompletionSnapshotDetail,
  experimentActionsAPI,
} from '@/lib/api/endpoints/experiment-actions';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { DesignAnalysisPlanPanel } from '../components/design-analysis-plan-panel';
import { StudyResults } from '../components/study-results';
import { initial, plan, respond, setupRequests } from './analysis-plan-fixtures';
import { experiment, ids, preparedResponse, study } from './study-results-fixtures';

vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: {
        matrix: vi.fn(),
        summary: vi.fn(),
        effects: vi.fn(),
        effectsCapture: vi.fn(),
        exportMatrix: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock(
  '@/lib/api/endpoints/analysis-choices',
  () =>
    ({
      analysisChoicesAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/analysis-choices')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: { list: vi.fn(), jobs: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: { references: vi.fn(), snapshot: vi.fn(), snapshots: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => false,
    retains: (capability: string) => capability === 'response_jobs.read',
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
const access = vi.hoisted(() => ({ role: 'viewer' }));

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { create: vi.fn(), kinds: vi.fn(), requests: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: access.role } },
  }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  access.role = 'viewer';
  vi.mocked(studyResultsAPI.matrix).mockResolvedValue(study());
  vi.mocked(analysisChoicesAPI.list).mockResolvedValue({
    choices: {},
    facts: {},
    labels: { kinds: {}, levels: {}, affects: {}, facts: {} },
    response_authoring: responseAuthoring,
  });
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
});

afterEach(() => vi.unstubAllGlobals());

function renderStudy(ui: ReactElement) {
  return renderAt('/', ui, { wrapper: testQueryWrapper() });
}

it('renders the completion fit and refusal in the Effects tab', async () => {
  const saved = effectsPayload.responses[0];
  const captured = { ...saved, label: 'Titer at completion' };
  const snapshot: CompletionSnapshotDetail = {
    id: ids.manifest,
    experiment_id: experiment.id,
    record_revision: '7',
    context_revision: '3',
    conclusion: 'Frozen conclusion',
    change_id: ids.manifest,
    receipt_id: ids.manifest,
    actor: 'Scientist',
    actor_principal_id: ids.manifest,
    reason: null,
    digest: 'a'.repeat(64),
    created_at: '2026-09-05T00:00:00Z',
    context: {
      schema_version: 1,
      catalogue_epoch: '3',
      experiment: {
        id: experiment.id,
        name: 'Study',
        record_revision: '7',
        context_revision: '3',
      },
      design_units: [],
      conditions: [],
      factors: [],
      factor_versions: [],
      catalogue_units: [],
      runs: [],
    },
    scalar_pins: { pins: [], total: 0, limit: 50, offset: 0 },
    effects_captures: [
      {
        id: ids.analysisResult,
        cause: 'completion',
        created_at: '2026-09-05T00:00:00Z',
        plan_revision_id: ids.plan,
        model_version: 1,
        response: captured,
      },
    ],
    response_manifest: {
      schema_version: 3,
      availability: 'prepared',
      acknowledge_incomplete: true,
      incomplete_reasons: ['non_value_response'],
      matrix: PreparedStudySchema.parse(
        study({
          responses: [
            preparedResponse,
            { ...preparedResponse, id: ids.secondResponse, label: 'Yield', position: 2 },
          ],
        })
      ),
      effects: [
        { response_id: saved.response_id, capture_id: ids.analysisResult, refusal: null },
        { response_id: ids.secondResponse, capture_id: null, refusal: 'non_positive_response' },
      ],
    },
  };
  vi.mocked(experimentActionsAPI.snapshots).mockResolvedValue({
    snapshots: [snapshot],
    total: 1,
    limit: 20,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.snapshot).mockResolvedValue(snapshot);

  const user = userEvent.setup();
  await renderStudy(<StudyResults experiment={{ ...experiment, status: 'completed' }} active />);
  await user.click(screen.getByRole('tab', { name: 'Effects' }));

  expect(await screen.findByRole('heading', { name: /Effects at completion/ })).toBeVisible();
  expect(screen.getByRole('region', { name: 'Effects for Titer at completion' })).toBeVisible();
  expect(screen.getByText(/Yield · Non positive response/i)).toBeVisible();
  expect(studyResultsAPI.effects).not.toHaveBeenCalled();
});

it('opens a history capture in the shared Effects renderer', async () => {
  const response = {
    ...effectsPayload.responses[0],
    label: 'Prior fit',
    analysis_plan_revision: 3,
  };
  vi.mocked(studyResultsAPI.effectsCapture).mockResolvedValue({
    id: ids.manifest,
    cause: 'plan_revision',
    created_at: '2026-09-05T00:00:00Z',
    plan_revision_id: ids.plan,
    model_version: 1,
    response,
  });
  await renderStudy(<StudyResults experiment={experiment} captureId={ids.manifest} active />);
  expect(
    await screen.findByRole('heading', { name: 'Effects from analysis plan revision 3' })
  ).toBeVisible();
  expect(screen.getByRole('region', { name: 'Effects for Prior fit' })).toBeVisible();
  expect(studyResultsAPI.effectsCapture).toHaveBeenCalledWith(
    experiment.id,
    ids.manifest,
    expect.anything()
  );
});

it('links the revision history to the retained Effects response', async () => {
  const responseId = 'aaaaaaaa-1111-4222-8333-444444444444';
  const captureId = 'bbbbbbbb-1111-4222-8333-444444444444';
  const revision = {
    ...initial,
    revision: 2,
    cause: 'revision' as const,
    after_results: true,
    effects_captures: { [responseId]: captureId },
  };
  setupRequests({
    read: () =>
      respond({
        ...plan,
        current: revision,
        revisions: [revision],
        response_options: [
          { id: responseId, label: 'Titer', scale: 'raw', retired: false, unit_symbol: 'g/L' },
        ],
      }),
  });
  await renderStudy(
    <DesignAnalysisPlanPanel experimentId={experiment.id} active readOnlyReason="Completed" />
  );

  expect(
    await screen.findByRole('link', { name: 'Titer Effects before revision 2' })
  ).toHaveAttribute(
    'href',
    `/experiments/${experiment.id}?tab=results&effectsCapture=${captureId}`
  );
});

it('saves the selected live response as an Effects artifact', async () => {
  access.role = 'scientist';
  const response = effectsPayload.responses[0];
  vi.mocked(studyResultsAPI.effects).mockResolvedValue(effectsPayload);
  vi.mocked(artifactsAPI.kinds).mockResolvedValue(kindsRead());
  vi.mocked(artifactsAPI.create).mockResolvedValue(createReceipt('artifact'));
  vi.mocked(experimentsAPI.list).mockResolvedValue({
    experiments: [experiment],
    total: 1,
    offset: 0,
    limit: 20,
  });
  const user = userEvent.setup();
  await renderStudy(<StudyResults experiment={experiment} active />);
  await user.click(screen.getByRole('tab', { name: 'Effects' }));

  const fit = await screen.findByRole('region', { name: 'Effects of Titer' });
  const withheld = effectsPayload.responses.find(({ outcome }) => outcome === 'withheld');
  expect(
    within(screen.getByRole('region', { name: `Effects of ${withheld?.label}` })).queryByRole(
      'button',
      { name: 'Save as artifact' }
    )
  ).not.toBeInTheDocument();
  await user.click(within(fit).getByRole('button', { name: 'Save as artifact' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
  const save = dialog.getByRole('button', { name: 'Save artifact' });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  expect(await dialog.findByRole('link', { name: 'Open artifact' })).toBeVisible();
  expect(artifactsAPI.create).toHaveBeenCalledWith(
    {
      kind: 'effects:v1',
      schema_version: 1,
      title: 'Effects · Titer',
      experiment_id: experiment.id,
      response_id: response.response_id,
    },
    'inline',
    expect.any(String)
  );
});
