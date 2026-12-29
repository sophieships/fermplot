import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { vi } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { renderApp } from '@/__tests__/test-app';
import type { TestAuth } from '@/__tests__/test-auth';
import { curationActionFixture } from '@/lib/api/endpoints/__tests__/curation-fixtures';
import type { CurationAction } from '@/lib/api/endpoints/curation';
import { CurationPanel } from '../curation-panel';

export const ACTIONS = '/api/runs/{run_id}/curation-actions';
export const REVERSE = '/api/curation/actions/{action_id}/reverse';
export const RUN_INGESTIONS = '/api/runs/{run_id}/ingestions';
export const RUN_ID = 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa';

export const markSuspect = curationActionFixture(RUN_ID);

export const actionPage = (
  actions: CurationAction[],
  { total = actions.length, offset = 0 } = {}
) => ({ run_id: RUN_ID, total, limit: 50, offset, actions });

/** Serves a run with this curation history, no curated metric and no open reversal. */
export function serveHistory(...actions: CurationAction[]): ApiFetchStub {
  const api = stubApiFetch();
  api.on('get', ACTIONS, actionPage(actions));
  api.on('get', '/api/runs/{run_id}/curation-metrics', { metrics: [] });
  api.on('get', RUN_INGESTIONS, { run_id: RUN_ID, jobs: [] });
  return api;
}

export async function renderCuration(auth: TestAuth = { role: 'scientist' }) {
  const onRunDataChanged = vi.fn();
  const ui = <CurationPanel runId={RUN_ID} onRunDataChanged={onRunDataChanged} />;
  return { ...(await renderApp(ui, { auth })), onRunDataChanged };
}

/** The history row of the action with this label. */
export async function historyRow(label: string) {
  return within(await screen.findByRole('row', { name: new RegExp(`^${label}`) }));
}

/** Reverses the named action through its dialog, and answers its history button. */
export async function reverse(label: string, reason: string) {
  const button = await screen.findByRole('button', { name: `Reverse ${label}` });
  await userEvent.click(button);
  const dialog = within(screen.getByRole('dialog', { name: 'Reverse curation action' }));
  await userEvent.type(dialog.getByLabelText('Reason'), reason);
  await userEvent.click(dialog.getByRole('radio', { name: 'Data curation' }));
  await userEvent.click(dialog.getByRole('button', { name: 'Reverse action' }));
  return button;
}
