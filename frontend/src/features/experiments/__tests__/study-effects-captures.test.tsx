import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub } from '@/__tests__/fetch-stub';
import { createReceipt } from '@/__tests__/fixtures/artifact-test-fixtures';
import { effectsPayload } from '@/__tests__/fixtures/study-effects-fixtures';
import { jsonResponse } from '@/__tests__/json-response';
import type { CompletionSnapshotDetail } from '@/lib/api/endpoints/experiment-actions';
import { PreparedStudySchema } from '@/lib/validation/prepared-study.schema';
import { StudyResults } from '../components/study-results';
import { renderStudy } from './api-fixtures';
import { experiment, ids, preparedResponse, study } from './study-results-fixtures';
import { openStudyResults, serveStudyResults } from './study-results-harness';

const EFFECTS = '/api/experiments/{experiment_id}/effects';
const viewer = { auth: { role: 'viewer' } } as const;
let api: ApiFetchStub;

beforeEach(() => {
  api = serveStudyResults();
});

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
  api.on('get', '/api/experiments/{experiment_id}/completion-snapshots', {
    snapshots: [snapshot],
    total: 1,
    limit: 20,
    offset: 0,
  });
  api.on('get', '/api/experiments/{experiment_id}/completion-snapshots/{snapshot_id}', () =>
    jsonResponse(snapshot)
  );

  const user = userEvent.setup();
  await renderStudy(
    <StudyResults experiment={{ ...experiment, status: 'completed' }} active />,
    viewer
  );
  await user.click(screen.getByRole('tab', { name: 'Effects' }));

  expect(await screen.findByRole('heading', { name: /Effects at completion/ })).toBeVisible();
  expect(screen.getByRole('region', { name: 'Effects for Titer at completion' })).toBeVisible();
  expect(screen.getByText(/Yield · Non positive response/i)).toBeVisible();
  expect(api.requestsTo('get', EFFECTS)).toHaveLength(0);
});

it('saves the selected live response as an Effects artifact', async () => {
  const response = effectsPayload.responses[0];
  api.on('get', EFFECTS, effectsPayload);
  api.on('post', '/api/artifacts', createReceipt('artifact'));
  api.on('get', '/api/experiments', {
    experiments: [experiment],
    total: 1,
    offset: 0,
    limit: 20,
  });
  const { user } = await openStudyResults('Effects');

  await user.click(await screen.findByRole('radio', { name: 'Biomass' }));
  expect(
    within(screen.getByRole('region', { name: 'Effects of Biomass' })).queryByRole('button', {
      name: 'Save as artifact',
    })
  ).not.toBeInTheDocument();
  await user.click(screen.getByRole('radio', { name: 'Titer' }));
  const fit = screen.getByRole('region', { name: 'Effects of Titer' });
  await user.click(within(fit).getByRole('button', { name: 'Save as artifact' }));
  const dialog = within(await screen.findByRole('dialog', { name: 'Save as artifact' }));
  const save = dialog.getByRole('button', { name: 'Save artifact' });
  await waitFor(() => expect(save).toBeEnabled());
  await user.click(save);
  expect(await dialog.findByRole('link', { name: 'Open artifact' })).toBeVisible();
  const { body, headers } = api.lastRequest('post', '/api/artifacts');
  expect(body).toEqual({
    spec: {
      kind: 'effects:v1',
      schema_version: 1,
      title: 'Effects · Titer',
      experiment_id: experiment.id,
      response_id: response.response_id,
    },
  });
  expect(headers.get('Idempotency-Key')).toBeTruthy();
});
