import { act, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { openModalId, renderInChrome } from '@/__tests__/app-chrome';
import { type ApiFetchStub, deferredReply, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import type { TestUser } from '@/__tests__/test-auth';
import type { SessionCapabilities } from '@/lib/api/endpoints/capabilities';
import { AppSidebar } from '../app-sidebar';

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
const user = { workspaceId };
const platformAdmin = { workspaceId, principal: { platform_roles: ['admin'] } };

let api: ApiFetchStub;

function capabilities(enabled: { artifacts?: boolean; reports?: boolean } = {}) {
  return sessionCapabilities({
    workspaceId,
    capabilities: {
      artifacts: { enabled: enabled.artifacts ?? false, operations: [] },
      reports: { enabled: enabled.reports ?? false, operations: [] },
    },
  });
}

/** Renders the sidebar and waits until the capability answer has reached it. */
async function renderSidebar({ url = '/', auth = user }: { url?: string; auth?: TestUser } = {}) {
  const view = await renderInChrome(<AppSidebar />, { url, auth });
  await waitFor(() => expect(view.queryClient.isFetching()).toBe(0));
  return view;
}

beforeEach(() => {
  api = stubApiFetch();
  api.on('get', '/api/capabilities', capabilities());
  api.on('get', '/api/access-requests', { requests: [], total: 0 });
});

describe('AppSidebar information architecture', () => {
  it('lists the saved-evidence surfaces only while the artifacts capability is on', async () => {
    const { unmount } = await renderSidebar();
    for (const name of ['Artifacts', 'Boards']) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
    }
    unmount();

    api.on('get', '/api/capabilities', capabilities({ artifacts: true }));
    await renderSidebar();
    expect(screen.getByRole('link', { name: 'Artifacts' })).toHaveAttribute('href', '/artifacts');
    expect(screen.getByRole('link', { name: 'Boards' })).toHaveAttribute('href', '/boards');
  });

  it('puts everyday work before analysis and setup', async () => {
    await renderSidebar();

    expect(
      screen
        .getAllByRole('link')
        .slice(1, 5)
        .map((link) => link.textContent)
    ).toEqual(['Dashboard', 'Upload', 'Runs', 'Compare']);
    for (const label of ['Analyze', 'Setup']) {
      expect(screen.getByText(label)).toBeInTheDocument();
    }
    for (const [name, href] of [
      ['Dashboard', '/'],
      ['Experiments', '/experiments'],
      ['Runs', '/runs'],
      ['Compare', '/analytics/compare'],
      ['Analytics', '/analytics'],
      ['Upload', '/upload'],
      ['Data library', '/data-library'],
      ['Metrics', '/data-library/metrics'],
      ['Source profiles', '/data-library/source-profiles'],
    ] as const) {
      expect(screen.getByRole('link', { name })).toHaveAttribute('href', href);
    }
  });

  it('shows the Admin group only to platform admins', async () => {
    await renderSidebar();
    expect(screen.queryByText('Admin')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Access requests' })).not.toBeInTheDocument();

    await renderSidebar({ auth: platformAdmin });
    expect(screen.getByText('Admin')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Access requests' })).toHaveAttribute(
      'href',
      '/admin/access-requests'
    );
  });

  it('asks for the pending count only on behalf of platform admins', async () => {
    await renderSidebar();
    expect(api.requestsTo('get', '/api/access-requests')).toHaveLength(0);

    await renderSidebar({ auth: platformAdmin });
    const request = api.lastRequest('get', '/api/access-requests');
    expect(request.query.get('status')).toBe('pending');
    expect(request.headers.has('X-Workspace-ID')).toBe(false);
  });

  it('shows the pending count beside Access requests, and nothing when it is unknown', async () => {
    api.on('get', '/api/access-requests', { requests: [], total: 3 });
    const { unmount } = await renderSidebar({ auth: platformAdmin });
    expect(screen.getByRole('status', { name: '3 pending' })).toHaveTextContent('3');
    unmount();

    api.on('get', '/api/access-requests', refusal(503, 'Unavailable'));
    await renderSidebar({ auth: platformAdmin });
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('opens the help dialog through the shared modal state', async () => {
    await renderSidebar();

    await userEvent.click(screen.getByRole('button', { name: 'Get help' }));

    expect(openModalId()).toBe('help');
  });

  it('routes no secondary item to a link', async () => {
    await renderSidebar();

    for (const title of ['Settings', 'Get help', 'Search']) {
      expect(screen.queryByRole('link', { name: title })).not.toBeInTheDocument();
    }
  });
});

describe('AppSidebar active item', () => {
  function activeLinkNames(): string[] {
    return screen
      .getAllByRole('link')
      .filter((link) => link.getAttribute('data-active') === 'true')
      .map((link) => link.textContent ?? '');
  }

  it.each([
    ['/', 'Dashboard'],
    ['/experiments', 'Experiments'],
    ['/experiments/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Experiments'],
    ['/runs', 'Runs'],
    ['/runs/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Runs'],
    ['/analytics', 'Analytics'],
    ['/analytics/compare', 'Compare'],
    ['/data-library', 'Data library'],
    ['/data-library/metrics', 'Metrics'],
    ['/data-library/source-profiles/aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Source profiles'],
    ['/upload', 'Upload'],
    ['/admin/access-requests', 'Access requests'],
  ])('marks exactly one item active on %s', async (pathname, expected) => {
    await renderSidebar({ url: pathname, auth: platformAdmin });

    expect(activeLinkNames()).toEqual([expected]);
  });

  it('marks nothing active on a route no nav item owns', async () => {
    await renderSidebar({ url: '/settings/profile', auth: platformAdmin });

    expect(activeLinkNames()).toEqual([]);
  });
});

it('shows Reports only after successful enabled discovery', async () => {
  const reportsLink = () => screen.queryByRole('link', { name: 'Reports' });
  const discovery = deferredReply<SessionCapabilities>();
  api.on('get', '/api/capabilities', discovery.promise);
  let auth: TestUser = user;
  const view = await renderInChrome(<AppSidebar />, { auth: () => auth });
  expect(reportsLink()).toBeNull();

  discovery.resolve(capabilities({ reports: true }));
  expect(await screen.findByRole('link', { name: 'Reports' })).toHaveAttribute('href', '/reports');

  auth = { ...user, isSwitching: true };
  view.rerender(<AppSidebar />);
  expect(reportsLink()).toBeNull();
  auth = user;
  view.rerender(<AppSidebar />);
  expect(await screen.findByRole('link', { name: 'Reports' })).toBeInTheDocument();

  const rediscover = () =>
    act(() => view.queryClient.refetchQueries({ queryKey: ['session-capabilities'] }));
  api.on('get', '/api/capabilities', refusal(500, 'Discovery failed'));
  await rediscover();
  await waitFor(() => expect(reportsLink()).toBeNull());

  api.on('get', '/api/capabilities', capabilities({ reports: true }));
  await rediscover();
  expect(await screen.findByRole('link', { name: 'Reports' })).toBeInTheDocument();
  api.on('get', '/api/capabilities', capabilities({ reports: false }));
  await rediscover();
  await waitFor(() => expect(reportsLink()).toBeNull());
});
