import { cleanup, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { signIn } from '@/__tests__/auth-form';
import {
  artifactRead,
  page,
  versionedDetail,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { renderAt } from '@/__tests__/memory-router';
import { type TestUser } from '@/__tests__/test-auth';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import { authAPI } from '@/lib/api/endpoints/auth';
import { metricsAPI } from '@/lib/api/endpoints/metrics';
import { APIError } from '@/lib/api/errors';
import { DemoEntry } from '../components/demo-entry';

vi.mock(
  '@/lib/api/endpoints/auth',
  () =>
    ({
      authAPI: { startDemo: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/auth')>
);

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: { list: vi.fn(), get: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);

vi.mock(
  '@/lib/api/endpoints/metrics',
  () =>
    ({
      metricsAPI: { list: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/metrics')>
);

const principal = principalFixture({
  id: '00000000-0000-0000-0000-000000000300',
  display_name: 'Demo visitor',
  email: null,
  demo: true,
});

const runIds = [
  'a0000000-0000-4000-8000-000000000001',
  'a0000000-0000-4000-8000-000000000002',
  'a0000000-0000-4000-8000-000000000003',
];
const lead = {
  id: 'b0000000-0000-4000-8000-000000000001',
  biomass: 'c0000000-0000-4000-8000-000000000001',
  glucose: 'c0000000-0000-4000-8000-000000000002',
};
const later = 'b0000000-0000-4000-8000-000000000002';

function overlay(artifactId: string, runs: string[], metricIds: string[] | null) {
  const version = versionRead({ artifact_id: artifactId });
  if (version.spec.kind !== 'timeseries:v1') throw new Error('fixture is not an overlay');
  return versionedDetail({
    artifact: artifactRead({ id: artifactId }),
    head_version: {
      ...version,
      spec: {
        ...version.spec,
        query: { ...version.spec.query, run_ids: runs, metric_ids: metricIds },
      },
    },
  });
}

function metricItem(id: string, code: string) {
  return metricFixture(code, code, { id, updated_at: '2026-09-01T00:00:00Z' });
}

let signedInAs: TestUser;

describe('DemoEntry', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    signedInAs = { signIn, principal: null };
  });

  afterEach(() => {
    cleanup();
  });

  it('starts the demo session and opens Compare on the oldest overlay', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    vi.mocked(artifactsAPI.list)
      .mockResolvedValueOnce(
        page([artifactRead({ id: later, created_at: '2026-09-03T00:00:00Z' })], 'next')
      )
      .mockResolvedValueOnce(
        page([artifactRead({ id: lead.id, created_at: '2026-09-01T00:00:00Z' })])
      );
    vi.mocked(artifactsAPI.get).mockResolvedValue(
      overlay(lead.id, runIds, [lead.glucose, lead.biomass])
    );
    vi.mocked(metricsAPI.list).mockResolvedValue({
      metrics: [metricItem(lead.biomass, 'biomass'), metricItem(lead.glucose, 'glucose')],
      total: 2,
    });
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.pathname).toBe('/analytics/compare'));
    expect(router.history.length).toBe(1);
    const destination = new URL(router.state.location.href, 'https://fermplot.test');
    expect(destination.searchParams.get('runs')).toBe(runIds.join(','));
    expect(destination.searchParams.get('metrics')).toBe('glucose,biomass');
    expect(artifactsAPI.list).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'timeseries:v1' })
    );
    expect(artifactsAPI.get).toHaveBeenCalledWith(lead.id);
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(authAPI.startDemo).toHaveBeenCalledTimes(1);
  });

  it('goes to the runs when the workspace has no overlay', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    vi.mocked(artifactsAPI.list).mockResolvedValue(page([]));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
    expect(artifactsAPI.get).not.toHaveBeenCalled();
  });

  it('goes to the runs when the overlay holds a single run', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    vi.mocked(artifactsAPI.list).mockResolvedValue(page([artifactRead({ id: lead.id })]));
    vi.mocked(artifactsAPI.get).mockResolvedValue(overlay(lead.id, runIds.slice(0, 1), null));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
  });

  it('goes to the runs when the artifacts cannot be read', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    vi.mocked(artifactsAPI.list).mockRejectedValue(new APIError(503, 'Service Unavailable'));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('sends a signed-in user to the app without starting a demo session', async () => {
    signedInAs = {
      signIn,
      principal: { ...principal, demo: false, email: 'scientist@fermplot.com' },
    };
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
    expect(authAPI.startDemo).not.toHaveBeenCalled();
    expect(signIn).not.toHaveBeenCalled();
  });

  it('waits for the current identity before starting the demo', async () => {
    vi.mocked(authAPI.startDemo).mockResolvedValue(principal);
    signedInAs = { signIn, principal: null, isLoading: true };
    const { rerender } = await renderAt('/demo', <DemoEntry />, { auth: () => signedInAs });
    expect(authAPI.startDemo).not.toHaveBeenCalled();

    signedInAs = { signIn, principal: null };
    rerender(<DemoEntry />);

    await waitFor(() => expect(signIn).toHaveBeenCalledWith(principal));
    expect(authAPI.startDemo).toHaveBeenCalledTimes(1);
  });

  it('sends a user the server reports as signed in to the app', async () => {
    vi.mocked(authAPI.startDemo).mockRejectedValue(new APIError(409, 'Conflict'));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(signIn).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    [404, 'Not Found'],
    [503, 'Service Unavailable'],
  ])('says the demo is unavailable on %i and links onward', async (status, text) => {
    vi.mocked(authAPI.startDemo).mockRejectedValue(new APIError(status, text));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The demo is not available right now'
    );
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login');
    expect(screen.getByRole('link', { name: 'Request access' })).toHaveAttribute(
      'href',
      '/request-access'
    );
    expect(signIn).not.toHaveBeenCalled();
    expect(router.state.location.href).toBe('/demo');
  });
});
