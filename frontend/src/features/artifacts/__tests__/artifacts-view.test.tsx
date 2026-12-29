import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { artifactRead, freshness, ids, page } from '@/__tests__/fixtures/artifact-test-fixtures';
import { chooseOption } from '@/__tests__/select-option';
import { renderWithProviders } from '@/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { APIError } from '@/lib/api/errors';
import ArtifactsView from '../artifacts-view';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: {
        list: vi.fn(),
        get: vi.fn(),
        versions: vi.fn(),
        preview: vi.fn(),
        create: vi.fn(),
        requests: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
const session = vi.hoisted(() => ({ role: 'technician' }));

const signedInAs = () => ({ role: session.role });

const list = vi.mocked(artifactsAPI.list);

beforeEach(() => {
  vi.clearAllMocks();
  session.role = 'technician';
});

describe('artifacts list', () => {
  it('offers a viewer no way to create an artifact', async () => {
    session.role = 'viewer';
    list.mockResolvedValue(page([]));
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(
      await screen.findByText('No artifact has been saved in this workspace yet.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'New artifact' })).not.toBeInTheDocument();
  });

  it('offers a technician to create an artifact', async () => {
    list.mockResolvedValue(page([]));
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(await screen.findByRole('button', { name: 'New artifact' })).toBeInTheDocument();
  });

  it('reports an empty workspace rather than an empty table', async () => {
    list.mockResolvedValue(page([]));
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(
      await screen.findByText('No artifact has been saved in this workspace yet.')
    ).toBeInTheDocument();
  });

  it('holds the table skeleton while the first page is in flight', async () => {
    list.mockReturnValue(new Promise(() => undefined));
    const { container } = await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
  });

  it('offers a retry when the list cannot be loaded', async () => {
    list.mockRejectedValue(new APIError(500, 'Server error'));
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(
      await screen.findByText('The server could not complete that. Try again shortly.')
    ).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();
    expect(
      screen.queryByText('No artifact has been saved in this workspace yet.')
    ).not.toBeInTheDocument();

    const calls = list.mock.calls.length;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(list.mock.calls.length).toBeGreaterThan(calls));
  });

  it('says a stale cursor belongs to another search rather than reporting a failure', async () => {
    list.mockRejectedValue(
      new APIError(422, 'Unprocessable', { detail: { code: 'invalid_cursor' } })
    );
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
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
    list.mockResolvedValue(page([artifact]));

    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });

    const row = await screen.findByRole('row', { name: /Synthetic titer/ });
    expect(row).toHaveTextContent('Unknown artifact kind');
    expect(row).toHaveTextContent('Unknown status');
    expect(within(row).getByTitle('Data status unknown: An input changed')).toHaveTextContent(
      'Data status unknown'
    );
  });

  it('shows one status, the most severe, and lists every problem in its title', async () => {
    list.mockResolvedValue(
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
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    const row = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(row.getByText('Cannot display')).toBeInTheDocument();
    expect(
      row.getByTitle('Cannot display; Data changed: a consumed run changed; Shows an older version')
    ).toBeInTheDocument();
  });

  it('shows Up to date for a fresh artifact and Data changed for a stale artifact', async () => {
    list.mockResolvedValue(
      page([
        artifactRead(),
        artifactRead({
          id: ids.version,
          title: 'Stale titer',
          freshness: freshness({ data_state: 'stale', reasons: ['run_changed'] }),
        }),
      ])
    );
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });

    const freshRow = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(freshRow.getByRole('cell', { name: 'Up to date' })).toBeInTheDocument();

    const staleRow = within(screen.getByRole('row', { name: /Stale titer/ }));
    expect(staleRow.getByRole('cell', { name: 'Data changed' })).toBeInTheDocument();
    expect(staleRow.queryByText('Up to date')).not.toBeInTheDocument();
  });

  it('says what each artifact covers, when it was created and by whom', async () => {
    list.mockResolvedValue(
      page([
        artifactRead({
          scope: { run_count: 3, metric_count: 1, response_count: null, citation_count: null },
          created_at: '2026-09-15T12:00:00Z',
        }),
      ])
    );
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    const row = within(await screen.findByRole('row', { name: /Synthetic titer/ }));
    expect(row.getByText('3 runs · 1 metric')).toBeInTheDocument();
    expect(row.getByText('15 Sep 2026')).toBeInTheDocument();
    expect(row.getByText('Sophie')).toBeInTheDocument();
  });

  it('says an artifact has no results yet instead of showing a blank cell', async () => {
    list.mockResolvedValue(
      page([artifactRead({ head_materialization_id: null, freshness: null, version_count: 1 })])
    );
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    expect(await screen.findByText('No results yet')).toBeInTheDocument();
  });

  it('asks the server to narrow by state, kind and data freshness', async () => {
    list.mockResolvedValue(page([artifactRead()]));
    const user = userEvent.setup();
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    await screen.findByText('Synthetic titer');
    expect(list.mock.calls[0][0]).toMatchObject({ state: 'active' });

    await chooseOption(screen.getByLabelText('State'), 'Archived', user);
    await waitFor(() => expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ state: 'archived' }));

    await chooseOption(screen.getByLabelText('Kind'), 'KPI', user);
    await waitFor(() => expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ kind: 'kpi:v1' }));

    await chooseOption(screen.getByLabelText('Data'), 'Data changed', user);
    await waitFor(() =>
      expect(list.mock.calls.at(-1)?.[0]).toMatchObject({
        state: 'archived',
        kind: 'kpi:v1',
        freshness: 'stale',
      })
    );
    expect(screen.getByText(/a scan in progress, not the end/)).toBeInTheDocument();
  });

  it('narrows by version across the loaded pages and says that is what it did', async () => {
    list.mockResolvedValue(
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
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    await screen.findByText('Synthetic titer');

    await chooseOption(screen.getByLabelText('Display'), 'Shows an older version', user);
    await waitFor(() => expect(screen.queryByText('Synthetic titer')).not.toBeInTheDocument());
    expect(screen.getByText('Older definition artifact')).toBeInTheDocument();
    expect(list.mock.calls.at(-1)?.[0]).not.toHaveProperty('definition');
    expect(screen.getByText(/narrows the 2 artifacts loaded so far/)).toBeInTheDocument();
  });

  it('keeps a short freshness-narrowed page open when the scan offers more', async () => {
    list.mockResolvedValue(page([], 'scan-2'));
    const user = userEvent.setup();
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    await chooseOption(screen.getByLabelText('Data'), 'Data unavailable', user);
    expect(
      await screen.findByText(
        'No artifact matched in the pages read so far. Load more to keep looking.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Load more' })).toBeInTheDocument();
  });

  it('follows the server cursor for the next page', async () => {
    list.mockResolvedValueOnce(page([artifactRead()], 'cursor-2'));
    list.mockResolvedValueOnce(
      page([artifactRead({ id: ids.version, title: 'Second page artifact' })])
    );
    const user = userEvent.setup();
    await renderWithProviders(<ArtifactsView />, { auth: signedInAs });
    await screen.findByText('Synthetic titer');

    await user.click(screen.getByRole('button', { name: 'Load more' }));
    expect(await screen.findByText('Second page artifact')).toBeInTheDocument();
    expect(list.mock.calls.at(-1)?.[0]).toMatchObject({ cursor: 'cursor-2' });
  });
});
