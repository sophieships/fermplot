import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { responseAuthoring } from '@/__tests__/fixtures/response';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { PreparedStudy, StudyEffectsRead } from '@/lib/api/endpoints/study-results';
import { EffectsView } from '../components/results-effects';
import { StudyResults } from '../components/study-results';
import { renderStudy, serveCapabilities, versioned } from './api-fixtures';
import { experiment, study } from './study-results-fixtures';

export const MATRIX = '/api/experiments/{experiment_id}/matrix';
const noRows = { total: 0, limit: 20, offset: 0 };

const noChoices = {
  choices: {},
  facts: {},
  labels: { kinds: {}, levels: {}, affects: {}, facts: {} },
  response_authoring: responseAuthoring,
};

/** Serves a study whose only content is `matrix`: no responses, jobs, references or factors. */
export function serveStudyResults(matrix: PreparedStudy = study()): ApiFetchStub {
  const api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', MATRIX, matrix);
  api.on('get', '/api/units', []);
  api.on('get', '/api/analysis-choices', noChoices);
  api.on('get', '/api/experiments/{experiment_id}/responses', () =>
    versioned({ ...noRows, responses: [] }, '7')
  );
  api.on('get', '/api/experiments/{experiment_id}/response-jobs', { ...noRows, jobs: [] });
  api.on('get', '/api/experiments/{experiment_id}/reference-runs', () =>
    versioned({ ...noRows, references: [] }, '7')
  );
  api.on('get', '/api/experiments/{experiment_id}/factors', () =>
    versioned({ ...noRows, factors: [] }, '7')
  );
  return api;
}

/** Opens the Results of the served study, on the tab named `tab`. */
export async function openStudyResults(tab?: string, role: TestUser['role'] = 'scientist') {
  const user = userEvent.setup();
  const view = await renderStudy(<StudyResults experiment={experiment} active />, {
    auth: { role },
  });
  if (tab) await user.click(await screen.findByRole('tab', { name: tab }));
  return { ...view, user };
}

/** Shows `effects` as the Effects tab prints them. */
export function renderEffects(effects: Pick<StudyEffectsRead, 'responses'>) {
  stubApiFetch().on('get', '/api/analysis-choices', noChoices);
  return renderApp(<EffectsView effects={effects} />);
}
