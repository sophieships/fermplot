import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { type ApiFetchStub, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import type { Experiment } from '@/lib/api/endpoints/experiments';
import ExperimentsView from '../experiments-view';
import { renderStudy, serveCapabilities } from './api-fixtures';

const LIST = '/api/experiments';
let api: ApiFetchStub;

function experiment(index: number, overrides: Partial<Experiment> = {}): Experiment {
  return {
    id: `${String(index).padStart(8, '0')}-1111-4222-8333-444444444444`,
    name: `Experiment ${index}`,
    description: null,
    status: 'active',
    editable: true,
    run_count: index,
    created_at: '2026-08-01T09:00:00Z',
    updated_at: '2026-08-02T09:00:00Z',
    objective: null,
    experiment_type: 'unknown',
    program: null,
    owner_membership_id: null,
    predecessor_id: null,
    record_revision: '0',
    context_revision: '0',
    planned_unit_count: 0,
    bound_unit_count: 0,
    started_at: null,
    completed_at: null,
    archived_at: null,
    archived_from_status: null,
    ...overrides,
  };
}

function serveExperiments(all: readonly Experiment[]) {
  api.on('get', LIST, ({ query }) => {
    const offset = Number(query.get('offset') ?? 0);
    const limit = Number(query.get('limit') ?? 50);
    const statuses = query.getAll('status');
    const search = query.get('search')?.toLowerCase() ?? '';
    const matching = all.filter(
      (item) =>
        (statuses.length === 0 || statuses.includes(item.status)) &&
        [item.name, item.description ?? ''].some((text) => text.toLowerCase().includes(search))
    );
    return {
      experiments: matching.slice(offset, offset + limit),
      total: matching.length,
      limit,
      offset,
    };
  });
}

const lastListParams = () => Object.fromEntries(api.lastRequest('get', LIST).query);

function renderLibrary(search = '') {
  return renderStudy(<ExperimentsView />, {
    url: search ? `/experiments?${search}` : '/experiments',
  });
}

beforeEach(() => {
  api = stubApiFetch();
  serveCapabilities(api);
});

describe('Experiment library', () => {
  it('searches on the server after a pause and starts again from the first page', async () => {
    const user = userEvent.setup();
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    const { router } = await renderLibrary('page=2');

    await screen.findByRole('link', { name: 'Experiment 51' });
    expect(lastListParams()).toEqual({ limit: '50', offset: '50' });

    await user.type(screen.getByRole('searchbox', { name: 'Search experiments' }), 'glucose');

    await waitFor(() =>
      expect(lastListParams()).toEqual({
        limit: '50',
        offset: '0',
        search: 'glucose',
      })
    );
    await waitFor(() => expect(router.state.location.href).toBe('/experiments?search=glucose'));
    expect(router.history.length).toBe(1);

    await user.clear(screen.getByRole('searchbox', { name: 'Search experiments' }));

    await waitFor(() => expect(lastListParams()).toEqual({ limit: '50', offset: '0' }));
  });

  it('filters by status with the two values the server accepts', async () => {
    const user = userEvent.setup();
    serveExperiments([experiment(1), experiment(2, { status: 'archived' })]);

    const { router } = await renderLibrary();

    await screen.findByRole('link', { name: 'Experiment 1' });
    await user.click(screen.getByRole('radio', { name: 'Archived' }));

    await waitFor(() =>
      expect(lastListParams()).toEqual({
        limit: '50',
        offset: '0',
        status: 'archived',
      })
    );
    expect(router.state.location.href).toBe('/experiments?status=archived');

    await user.click(screen.getByRole('radio', { name: 'All' }));

    await waitFor(() => expect(lastListParams()).toEqual({ limit: '50', offset: '0' }));
    expect(router.state.location.href).toBe('/experiments');
    expect(router.history.length).toBe(1);
  });

  it('pages through the workspace with Next and Previous', async () => {
    const user = userEvent.setup();
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    const { router } = await renderLibrary();

    await screen.findByRole('link', { name: 'Experiment 1' });
    const pages = screen.getByRole('navigation', {
      name: 'Experiment library pages',
    });
    expect(within(pages).getByRole('button', { name: 'Previous' })).toBeDisabled();
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 1–50 of 120 experiments');

    await user.click(within(pages).getByRole('button', { name: 'Next' }));

    await screen.findByRole('link', { name: 'Experiment 51' });
    expect(lastListParams()).toEqual({ limit: '50', offset: '50' });
    expect(router.state.location.href).toBe('/experiments?page=2');
    expect(router.history.length).toBe(2);
    expect(screen.getByText(/Showing/)).toHaveTextContent('Showing 51–100 of 120 experiments');
  });

  it('moves a page past the end back to the last one without a history entry', async () => {
    serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));

    const { router } = await renderLibrary('page=9');

    await waitFor(() => expect(router.state.location.href).toBe('/experiments?page=3'));
    await screen.findByRole('link', { name: 'Experiment 101' });
    expect(router.history.length).toBe(1);
  });
});

it('hides loaded rows when a refetch denies access', async () => {
  const user = userEvent.setup();
  serveExperiments([experiment(1)]);
  const { queryClient } = await renderLibrary();
  await screen.findByRole('link', { name: 'Experiment 1' });
  api.on('get', LIST, refusal(404, 'Not Found'));
  await act(() => queryClient.invalidateQueries());
  await screen.findByText('Not Found');
  expect(screen.queryByRole('link', { name: 'Experiment 1' })).toBeNull();
  api.on('get', LIST, () => new Promise<never>(() => {}));
  await user.type(screen.getByRole('searchbox'), 'another');
  await waitFor(() => expect(lastListParams().search).toBe('another'));
  expect(screen.queryByRole('link', { name: 'Experiment 1' })).toBeNull();
});

it('follows external URL changes while a search write is pending', async () => {
  const user = userEvent.setup();
  serveExperiments(Array.from({ length: 120 }, (_, index) => experiment(index + 1)));
  const { router } = await renderLibrary();
  await screen.findByRole('link', { name: 'Experiment 1' });
  await user.click(screen.getByRole('searchbox'));
  await user.paste('abandoned');
  await act(() => router.navigate({ href: '/experiments?search=Experiment&page=2' }));
  await screen.findByRole('link', { name: 'Experiment 51' });
  expect(screen.getByRole('searchbox')).toHaveValue('Experiment');
  await waitFor(() =>
    expect(lastListParams()).toEqual({
      search: 'Experiment',
      limit: '50',
      offset: '50',
    })
  );
  expect(router.state.location.href).toBe('/experiments?search=Experiment&page=2');
});
