import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, stubApiFetch } from '@/__tests__/fetch-stub';
import { artifactRead, freshness, ids, page } from '@/__tests__/fixtures/artifact-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import ArtifactsView from '../artifacts-view';
import { ARTIFACTS } from './artifact-api-stub';

let api: ApiFetchStub;
const lastQuery = () => Object.fromEntries(api.lastRequest('get', ARTIFACTS).query);
const openList = (auth: TestUser = {}) =>
  renderApp(<ArtifactsView />, { auth: { role: 'technician', ...auth } });

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', ARTIFACTS, page([]));
});

describe('artifacts list', () => {
  it('offers a viewer no way to create an artifact', async () => {
    await openList({ role: 'viewer' });
    expect(
      await screen.findByText('No artifact has been saved in this workspace yet.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New artifact' })).not.toBeInTheDocument();
  });

  it('shows one status, the most severe, and lists every problem in its title', async () => {
    api.on(
      'get',
      ARTIFACTS,
      page([
        artifactRead({
          freshness: freshness({
            data_state: 'stale',
            definition_state: 'older_version',
            render_state: 'unsupported',
            reasons: ['run_changed'],
          }),
        }),
      ])
    );
    await openList();
    const row = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(row.getByText('Cannot display')).toBeInTheDocument();
    expect(
      row.getByTitle('Cannot display; Data changed: a consumed run changed; Shows an older version')
    ).toBeInTheDocument();
  });

  it('asks the server to narrow by state, kind and data freshness', async () => {
    api.on('get', ARTIFACTS, page([artifactRead()]));
    const user = userEvent.setup();
    await openList();
    await screen.findByText('Synthetic titer');
    expect(lastQuery()).toMatchObject({ state: 'active' });

    await chooseOption(screen.getByLabelText('State'), 'Archived', user);
    await waitFor(() => expect(lastQuery()).toMatchObject({ state: 'archived' }));

    await chooseOption(screen.getByLabelText('Kind'), 'KPI', user);
    await waitFor(() => expect(lastQuery()).toMatchObject({ kind: 'kpi:v1' }));

    await chooseOption(screen.getByLabelText('Data'), 'Data changed', user);
    await waitFor(() =>
      expect(lastQuery()).toMatchObject({
        state: 'archived',
        kind: 'kpi:v1',
        freshness: 'stale',
      })
    );
    expect(screen.getByText(/a scan in progress, not the end/)).toBeInTheDocument();
  });

  it('keeps a short freshness-narrowed page open when the scan offers more', async () => {
    api.on('get', ARTIFACTS, page([], 'scan-2'));
    const user = userEvent.setup();
    await openList();
    await chooseOption(screen.getByLabelText('Data'), 'Data unavailable', user);
    expect(
      await screen.findByText(
        'No artifact matched in the pages read so far. Load more to keep looking.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Load more' })).toBeInTheDocument();
  });

  it('follows the server cursor for the next page', async () => {
    api.on(
      'get',
      ARTIFACTS,
      inTurn(
        page([artifactRead()], 'cursor-2'),
        page([artifactRead({ id: ids.version, title: 'Second page artifact' })])
      )
    );
    const user = userEvent.setup();
    await openList();
    await screen.findByText('Synthetic titer');

    await user.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('Second page artifact')).toBeInTheDocument();
    expect(lastQuery()).toMatchObject({ cursor: 'cursor-2' });
  });
});
