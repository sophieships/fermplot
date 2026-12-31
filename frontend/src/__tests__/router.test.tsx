import { act, cleanup, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { parseSearch } from '@/router';
import { stubAppApi } from './app-api';
import { type ApiFetchStub, deferredReply, refusal } from './fetch-stub';
import { emptyRunFacets } from './fixtures/run';
import { renderAppAt } from './memory-router';

let api: ApiFetchStub;

beforeEach(() => {
  api = stubAppApi();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

/** The page's own title, inside the shell's content column. */
const pageTitle = async (name: string) =>
  within(await screen.findByRole('main')).findByRole('heading', { level: 1, name });
const sidebarLink = () => screen.queryByRole('link', { name: 'Source profiles' });

describe('app routes', () => {
  it('renders a workspace page inside the shell, for the signed-in user', async () => {
    renderAppAt('/runs');

    expect(await pageTitle('Runs')).toBeInTheDocument();
    expect(sidebarLink()).toBeInTheDocument();
    expect(screen.getByText('Ada')).toBeInTheDocument();
  });

  it('replaces the whole shell when a page read finds the session revoked', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const reports = deferredReply<never>();
    api.on('get', '/api/report-publications', () => reports.promise);
    const router = renderAppAt('/reports');
    expect(await pageTitle('Reports')).toBeInTheDocument();
    expect(sidebarLink()).toBeInTheDocument();
    // Held, so the notice stays up instead of giving way to the sign-in page.
    router.history.block({ blockerFn: () => true, enableBeforeUnload: false });

    reports.resolve(refusal(401, { code: 'credential_revoked' }));

    expect(await screen.findByText('Returning to sign in…')).toBeInTheDocument();
    expect(sidebarLink()).not.toBeInTheDocument();
    expect(screen.queryByRole('main')).not.toBeInTheDocument();
  });

  it('renders the / dashboard inside the workspace shell', async () => {
    api.on('get', '/api/runs/facets', { total: 0, facets: emptyRunFacets });
    renderAppAt('/');
    expect(await screen.findByRole('link', { name: 'Upload a file' })).toHaveAttribute(
      'href',
      '/upload'
    );
    expect(await pageTitle('Dashboard')).toBeInTheDocument();
    expect(sidebarLink()).toBeInTheDocument();
  });

  it('renders an unknown path as not found inside the shell', async () => {
    renderAppAt('/no-such-page');

    expect(await screen.findByText('Page not found')).toBeInTheDocument();
    expect(sidebarLink()).toBeInTheDocument();
  });

  it('renders auth routes without the sidebar and titles the document', async () => {
    stubAppApi({ user: null });
    renderAppAt('/login');

    expect(await screen.findByLabelText('Password')).toBeInTheDocument();
    expect(sidebarLink()).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: /fermPlot/ })).toHaveAttribute('href', '/login');
    await waitFor(() => expect(document.title).toBe('Sign in · fermPlot'));
  });

  it('titles a page without its own title fermPlot', async () => {
    document.title = 'stale';
    renderAppAt('/runs');

    await waitFor(() => expect(document.title).toBe('fermPlot'));
  });

  it('opens a batch only for exactly one revision', async () => {
    const revision = '/api/source-profiles/{profile_id}/revisions/{revision_id}';
    const ingest = '/api/source-file-batches/{batch_id}/ingest';
    api.on('get', revision, refusal(404, 'Not found'));
    api.on('post', ingest, refusal(404, 'Not found'));
    renderAppAt('/data-library/source-profiles/p1/batch?revision=r1&batch=b1');
    expect(await pageTitle('Batch ingest')).toBeInTheDocument();
    await waitFor(() => expect(api.requestsTo('post', ingest)).toHaveLength(1));
    expect(api.lastRequest('get', revision).pathParams).toEqual({
      profile_id: 'p1',
      revision_id: 'r1',
    });
    expect(api.lastRequest('post', ingest).pathParams).toEqual({
      batch_id: 'b1',
    });
    cleanup();

    renderAppAt('/data-library/source-profiles/p1/batch?batch=b1');
    expect(await screen.findByText('Page not found')).toBeInTheDocument();
    cleanup();

    renderAppAt('/data-library/source-profiles/p1/batch?revision=r1&revision=r2');
    expect(await screen.findByText('Page not found')).toBeInTheDocument();
  });

  it('sends /dashboard to / with its query', async () => {
    const router = renderAppAt('/dashboard?sample=one&sample=two');

    expect(await pageTitle('Dashboard')).toBeInTheDocument();
    expect(router.state.location.href).toBe('/?sample=one&sample=two');
  });
});

describe('search strings', () => {
  it('reads a key named like an Object property as its own value', () => {
    expect(parseSearch('?constructor=literal&toString=one&toString=two')).toEqual({
      constructor: 'literal',
      toString: ['one', 'two'],
    });
  });

  it('keeps search values as the raw strings in the URL', async () => {
    const router = renderAppAt('/?q=123&q=0042&flag=');
    await pageTitle('Dashboard');

    expect(router.state.location.search).toEqual({ q: ['123', '0042'], flag: '' });
    expect(router.state.location.href).toBe('/?q=123&q=0042&flag=');

    await act(() => router.navigate({ href: '/?q=true' }));
    expect(router.state.location.search).toEqual({ q: 'true' });
    expect(router.state.location.href).toBe('/?q=true');
  });
});
