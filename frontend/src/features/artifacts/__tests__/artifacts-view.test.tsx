import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { artifactRead, freshness, ids, page } from '@/__tests__/fixtures/artifact-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import ArtifactsView from '../artifacts-view';
import { ARTIFACTS, pending } from './artifact-api-stub';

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
      await screen.findByText(
        'Save plots and tables as artifacts to use them on boards and in reports.'
      )
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New artifact' })).not.toBeInTheDocument();
  });

  it('offers a technician to create an artifact', async () => {
    await openList();
    expect(await screen.findByRole('button', { name: 'New artifact' })).toBeInTheDocument();
  });

  it('reports an empty workspace rather than an empty table', async () => {
    await openList();
    expect(
      await screen.findByText(
        'Save plots and tables as artifacts to use them on boards and in reports.'
      )
    ).toBeInTheDocument();
  });

  it('holds the table skeleton while the first page is in flight', async () => {
    api.on('get', ARTIFACTS, pending());
    const { container } = await openList();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('offers a retry when the list cannot be loaded', async () => {
    api.on('get', ARTIFACTS, new Response(null, { status: 500 }));
    await openList();
    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(
      screen.queryByText('Save plots and tables as artifacts to use them on boards and in reports.')
    ).not.toBeInTheDocument();

    const reads = api.requestsTo('get', ARTIFACTS).length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(api.requestsTo('get', ARTIFACTS).length).toBeGreaterThan(reads));
  });

  it('says a stale cursor belongs to another search rather than reporting a failure', async () => {
    api.on('get', ARTIFACTS, refusal(422, { code: 'invalid_cursor' }));
    await openList();
    expect(
      await screen.findByText(
        'This page cursor belongs to a different search. Start the listing again.'
      )
    ).toBeInTheDocument();
  });

  it('shows neutral labels for unfamiliar artifact state, kind and freshness', async () => {
    const artifactFreshness = freshness();
    Reflect.set(artifactFreshness, 'data_state', '__proto__');
    Reflect.set(artifactFreshness, 'reasons', ['constructor']);
    const artifact = artifactRead({ freshness: artifactFreshness });
    Reflect.set(artifact, 'state', 'paused');
    Reflect.set(artifact, 'kind', '__proto__');
    api.on('get', ARTIFACTS, page([artifact]));

    await openList();

    const row = await screen.findByRole('row', { name: /Synthetic titer/ });
    expect(row).toHaveTextContent('Unknown artifact kind');
    expect(row).toHaveTextContent('Unknown status');
    expect(within(row).getByTitle('Data status unknown: An input changed')).toHaveTextContent(
      'Data status unknown'
    );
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

  it('shows Up to date for a fresh artifact and Data changed for a stale artifact', async () => {
    api.on(
      'get',
      ARTIFACTS,
      page([
        artifactRead(),
        artifactRead({
          id: ids.version,
          title: 'Stale titer',
          freshness: freshness({ data_state: 'stale', reasons: ['run_changed'] }),
        }),
      ])
    );
    await openList();

    const freshRow = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(freshRow.getByRole('cell', { name: 'Up to date' })).toBeInTheDocument();

    const staleRow = within(screen.getByRole('row', { name: /Stale titer/ }));
    expect(staleRow.getByRole('cell', { name: 'Data changed' })).toBeInTheDocument();
    expect(staleRow.queryByText('Up to date')).not.toBeInTheDocument();
  });

  it('says what each artifact covers, when it was created and by whom', async () => {
    api.on(
      'get',
      ARTIFACTS,
      page([
        artifactRead({
          scope: { run_count: 3, metric_count: 1, response_count: null, citation_count: null },
          created_at: '2026-09-15T12:00:00Z',
        }),
      ])
    );
    await openList();
    const row = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(row.getByText('3 runs · 1 metric')).toBeInTheDocument();
    expect(row.getByText('15 Sep 2026')).toBeInTheDocument();
    expect(row.getByText('Sophie')).toBeInTheDocument();
  });

  it('says an artifact has no results yet instead of showing a blank cell', async () => {
    api.on(
      'get',
      ARTIFACTS,
      page([artifactRead({ head_materialization_id: null, freshness: null, version_count: 1 })])
    );
    await openList();
    expect(await screen.findByText('No results yet')).toBeInTheDocument();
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

  it('narrows by version across the loaded pages and says that is what it did', async () => {
    api.on(
      'get',
      ARTIFACTS,
      page([
        artifactRead(),
        artifactRead({
          id: ids.version,
          title: 'Older definition artifact',
          freshness: freshness({ definition_state: 'older_version' }),
        }),
      ])
    );
    const user = userEvent.setup();
    await openList();
    await screen.findByText('Synthetic titer');

    await chooseOption(screen.getByLabelText('Display'), 'Shows an older version', user);
    await waitFor(() => expect(screen.queryByText('Synthetic titer')).not.toBeInTheDocument());
    expect(screen.getByText('Older definition artifact')).toBeInTheDocument();
    expect(lastQuery()).not.toHaveProperty('definition');
    expect(screen.getByText(/narrows the 2 artifacts loaded so far/)).toBeInTheDocument();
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
