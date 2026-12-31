import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { artifactFixture } from '@/__tests__/artifact-fixtures';
import {
  artifactRead,
  createReceipt,
  materializationRead,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { frozenTreatments, reviewedTreatments } from '@/__tests__/fixtures/treatment-comparison';
import { VERSIONS } from './artifact-api-stub';
import { api, render, serveArtifact } from './artifact-detail-view-setup';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => <div data-testid="echarts" /> }));

const kind = 'treatment_comparison:v1';
type SavedSpec = Extract<ReturnType<typeof versionRead>['spec'], { kind: typeof kind }>;
const payload = frozenTreatments();
const { fingerprint, catalog_fingerprint, input_revisions, request } = reviewedTreatments();
const capture = {
  fingerprint,
  catalog_fingerprint,
  input_revisions,
  at_times: request.at_times ?? [],
};
const definition: SavedSpec = {
  kind,
  schema_version: 1,
  title: 'Feed study',
  request: payload.request as SavedSpec['request'],
  display: payload.display as SavedSpec['display'],
  capture,
};
const saved = {
  artifact: artifactRead({ kind }),
  head_materialization: materializationRead({ payload }),
  head_version: versionRead({ kind, title: 'Feed study', spec: definition }),
};

it('reopens as the saved charts and table without comparing the runs again', async () => {
  serveArtifact(saved);
  await render();
  const table = within(await screen.findByRole('region', { name: 'Treatment summary' }));
  expect(table.getByRole('row', { name: /^Control 3/ })).toHaveTextContent('3.75');
  await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
  expect(api.requestsTo('post', '/api/runs/compare')).toHaveLength(0);
});

it('shows a comparison as the server stored it, with the run that has no value', async () => {
  serveArtifact({
    ...saved,
    head_materialization: materializationRead({
      payload: artifactFixture('treatment-comparison-v1') as Record<string, unknown>,
    }),
  });
  await render();
  const table = within(await screen.findByRole('region', { name: 'Treatment summary' }));
  expect(table.getByRole('row', { name: /^Setpoint 1 2/ })).toHaveTextContent('-24.27 to 39.27');
  expect(table.getByRole('row', { name: /^Setpoint 2 2/ })).toHaveTextContent('3.00 g/Ln = 1');
  await waitFor(() => expect(screen.getAllByTestId('echarts')).toHaveLength(2));
  const charts = screen.getAllByRole('region', { name: /^(Synthetic artifact titer|Glucose)/ });
  expect(charts[0]).toHaveAccessibleName(/^Synthetic artifact titer/);
  await userEvent.click(screen.getByText('Show data: Readings at requested times'));
  expect(
    screen.getByRole('row', { name: /^Glucose concentration 1 Setpoint 2 Artifact run 3/ })
  ).toHaveTextContent('No usable value');
});

it('lets a new version change only the title', async () => {
  serveArtifact(saved);
  api.on('post', VERSIONS, createReceipt('artifact'));
  await render();
  await userEvent.click(await screen.findByRole('button', { name: 'New version' }));
  const dialog = within(screen.getByRole('dialog', { name: 'New definition' }));
  const title = dialog.getByRole('textbox');
  await userEvent.clear(title);
  await userEvent.type(title, 'Feed study, final');
  await userEvent.click(dialog.getByRole('button', { name: 'Save version' }));
  expect(api.lastRequest('post', VERSIONS).body).toEqual({
    spec: { ...definition, title: 'Feed study, final' },
  });
});

it('offers no blank definition when the saved one cannot be read', async () => {
  serveArtifact({ ...saved, head_version: versionRead({ kind, spec: { kind } as SavedSpec }) });
  await render();
  await screen.findByRole('region', { name: 'Treatment summary' });
  expect(screen.queryByRole('button', { name: 'New version' })).not.toBeInTheDocument();
});
