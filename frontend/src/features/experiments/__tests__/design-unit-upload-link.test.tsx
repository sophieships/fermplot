import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { renderWithProviders } from '@/__tests__/test-utils';
import type { PlannedUnit } from '@/lib/api/endpoints/experiment-design';
import type { ExperimentReceipt } from '@/lib/api/endpoints/experiments';
import { DesignConditionsPanel } from '../components/design-conditions-panel';
import { DesignFactorsPanel } from '../components/design-factors-panel';
import { DesignUnitsPanel } from '../components/design-units-panel';
import { uploadDestinationLink } from '../lib/experiment-utils';
import {
  command,
  connectionLost,
  plannedUnit,
  renderStudy,
  serveCapabilities,
  studyEtag,
  versioned,
} from './api-fixtures';
import { factor, snapshot } from './experiment-design-fixtures';

const UNITS = '/api/experiments/{experiment_id}/design-units';
const FACTORS = '/api/experiments/{experiment_id}/factors';
const CONDITIONS = '/api/experiments/{experiment_id}/conditions';
const experimentId = 'ffffffff-1111-4222-8333-444444444444';
const empty = plannedUnit({
  id: 'eeeeeeee-1111-4222-8333-444444444444',
  label: null,
  sample_role: 'treatment',
});
const bound: PlannedUnit = {
  ...empty,
  id: 'dddddddd-1111-4222-8333-444444444444',
  position: 2,
  current_run_id: 'bbbbbbbb-1111-4222-8333-444444444444',
};
const awaiting: PlannedUnit = {
  ...empty,
  design_role: 'validation',
  replicate_kind: 'independent',
  confirmation_status: 'awaiting_run',
};

let api: ApiFetchStub;
const serveUnits = (...units: PlannedUnit[]) =>
  api.on('get', UNITS, () => versioned({ units, total: units.length, limit: 20, offset: 0 }));
const saved = (operation: ExperimentReceipt['operation']): ExperimentReceipt => ({
  receipt_id: empty.id,
  idempotency_key: 'ui-test',
  status_code: 200,
  operation,
  committed_at: '2026-12-09T00:00:00Z',
  result: { kind: 'experiment', id: experimentId, record_revision: '2', context_revision: '2' },
});

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
  api.on('get', '/api/experiments/{experiment_id}', experimentFixture({ id: experimentId }));
  serveUnits(empty, bound);
});

it('offers an upload entry only for an empty active unit when the caller permits it', async () => {
  await renderWithProviders(
    <DesignUnitsPanel
      experimentId={experimentId}
      active
      readOnlyReason="Only workspace scientists and administrators can edit the experiment design."
      uploadLink={(row) => uploadDestinationLink(experimentId, row.id)}
    />
  );

  const link = await screen.findByRole('link', { name: 'Upload a file into Unit at position 1' });
  expect(link).toHaveAttribute('href', `/upload?experiment_id=${experimentId}&unit_id=${empty.id}`);
  expect(screen.queryByRole('link', { name: /Upload a file into Unit at position 2/ })).toBeNull();
  expect(screen.getByRole('link', { name: 'View execution' })).toBeInTheDocument();
});

it('shows no upload entry when the caller withholds it', async () => {
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );

  await screen.findByText('Unit at position 1');
  expect(screen.queryByRole('link', { name: /Upload a file/ })).toBeNull();
});
it('offers uploads only while a saved prediction awaits its first run', async () => {
  const closed: PlannedUnit = {
    ...awaiting,
    id: bound.id,
    position: 2,
    confirmation_status: 'closed',
  };
  serveUnits(awaiting, closed);
  await renderWithProviders(
    <DesignUnitsPanel
      experimentId={experimentId}
      active
      readOnlyReason={null}
      uploadLink={(row) => uploadDestinationLink(experimentId, row.id)}
    />
  );
  expect(await screen.findByText('Prediction check closed')).toBeVisible();
  expect(screen.getByRole('link', { name: /Upload a file/ })).toHaveAttribute(
    'href',
    `/upload?experiment_id=${experimentId}&unit_id=${empty.id}`
  );
});
it('locks the committed setting while allowing placement edits and retirement', async () => {
  serveUnits(awaiting);
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'Edit page' }));
  for (const label of [
    'Declared block',
    'Whole-plot label',
    'Sample role',
    'Design role',
    'Replicate group',
    'Replicate kind',
  ])
    expect(screen.getByLabelText(label)).toBeDisabled();
  expect(screen.getByLabelText('Placement')).toBeEnabled();
  await user.click(screen.getByRole('button', { name: 'Retire unit' }));
  expect(
    screen.getByText(/Retiring this unit permanently closes its prediction check/)
  ).toBeVisible();
});
it('saves recorded deviations while keeping the prediction settings fixed', async () => {
  serveUnits({ ...awaiting, current_run_id: bound.current_run_id, confirmation_status: 'bound' });
  api.on('get', '/api/experiments/{experiment_id}/factors', () => versioned(snapshot.data));
  api.on('get', '/api/units', []);
  api.on('get', CONDITIONS, () => versioned({ assignments: [], total: 0, limit: 2, offset: 0 }));
  api.on('put', CONDITIONS, saved('experiment.conditions.edit'));
  await renderWithProviders(
    <DesignConditionsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  const user = userEvent.setup();
  await user.selectOptions(await screen.findByLabelText('Planned unit'), empty.id);
  const planned = await screen.findByRole('button', { name: 'Edit planned conditions' });
  expect(planned).toBeDisabled();
  expect(planned).toHaveAccessibleDescription('The saved prediction fixes the planned conditions.');
  await user.click(screen.getByRole('button', { name: 'Edit recorded conditions' }));
  await user.type(screen.getByLabelText(/Recorded value/), '24');
  await user.type(screen.getByLabelText(/Provenance/), 'Probe');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  expect(await screen.findByText('Design changes saved.')).toBeVisible();
  expect(api.lastRequest('put', CONDITIONS).body).toEqual({
    assignments: [
      {
        unit_id: empty.id,
        factor_id: experimentId,
        kind: 'recorded',
        value_numeric: '24',
        provenance: 'Probe',
      },
    ],
  });
});

it('offers a page edit only while the page has an active unit', async () => {
  serveUnits({ ...empty, retired_at: '2026-08-01T09:00:00Z' });
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );

  await screen.findByRole('button', { name: 'Add planned unit' });
  expect(screen.queryByRole('button', { name: 'Edit page' })).toBeNull();
});

it('saves a whole-plot label through the planned unit editor', async () => {
  api.on('put', UNITS, saved('experiment.design_units.edit'));
  const user = userEvent.setup();
  await renderWithProviders(
    <DesignUnitsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  await user.click(await screen.findByRole('button', { name: 'Edit Unit at position 1' }));
  await user.type(screen.getByLabelText('Whole-plot label'), 'Media batch 3');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));
  await waitFor(() => expect(api.requestsTo('put', UNITS)).toHaveLength(1));
  expect(command(api.lastRequest('put', UNITS))).toEqual({
    path: `/api/experiments/${experimentId}/design-units`,
    body: { units: [{ id: empty.id, whole_plot_label: 'Media batch 3' }] },
    key: expect.stringMatching(/^ui-/),
    revision: studyEtag(),
  });
});

it('shows the failed factor read and refetches it on Retry', async () => {
  api.on('get', FACTORS, connectionLost);
  await renderStudy(
    <DesignFactorsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  expect(await screen.findByText('Network request failed')).toBeVisible();
  api.on('get', FACTORS, () => versioned(snapshot.data));
  await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('button', { name: 'Add factor' })).toBeVisible();
  expect(screen.queryByText('Network request failed')).toBeNull();
});

it('offers no page edit when every factor on the page is retired', async () => {
  const retired = { ...factor, retired_at: '2026-09-05T00:00:00Z' };
  api.on('get', FACTORS, () => versioned({ ...snapshot.data, factors: [retired] }));
  await renderStudy(
    <DesignFactorsPanel experimentId={experimentId} active readOnlyReason={null} />
  );
  await screen.findByRole('button', { name: 'Add factor' });
  expect(screen.queryByRole('button', { name: 'Edit page' })).toBeNull();
});
