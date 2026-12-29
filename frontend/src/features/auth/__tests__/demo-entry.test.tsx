import { screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { signIn } from '@/__tests__/auth-form';
import { inTurn, refusal, stubApiFetch } from '@/__tests__/fetch-stub';
import {
  artifactRead,
  page,
  versionedDetail,
  versionRead,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { principalFixture } from '@/__tests__/fixtures/principal';
import { jsonResponse } from '@/__tests__/json-response';
import { renderAt } from '@/__tests__/memory-router';
import { type TestUser } from '@/__tests__/test-auth';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { DemoEntry } from '../components/demo-entry';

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
  const { data, etag } = versionedDetail({
    artifact: artifactRead({ id: artifactId }),
    head_version: {
      ...version,
      spec: {
        ...version.spec,
        query: { ...version.spec.query, run_ids: runs, metric_ids: metricIds },
      },
    },
  });
  return jsonResponse(data, { headers: { ETag: etag } });
}

function metricItem(id: string, code: string) {
  return metricFixture(code, code, { id, updated_at: '2026-09-01T00:00:00Z' });
}

let signedInAs: TestUser;
let api: ReturnType<typeof stubApiFetch>;

describe('DemoEntry', () => {
  beforeEach(() => {
    signIn.mockReset();
    api = stubApiFetch();
    api.on('post', '/api/auth/demo', principal);
    signedInAs = { signIn, principal: null };
  });

  it('starts the demo session and opens Compare on the oldest overlay', async () => {
    api.on(
      'get',
      '/api/artifacts',
      inTurn(
        page([artifactRead({ id: later, created_at: '2026-09-03T00:00:00Z' })], 'next'),
        page([artifactRead({ id: lead.id, created_at: '2026-09-01T00:00:00Z' })])
      )
    );
    api.on(
      'get',
      '/api/artifacts/{artifact_id}',
      overlay(lead.id, runIds, [lead.glucose, lead.biomass])
    );
    api.on('get', '/api/metrics', {
      metrics: [metricItem(lead.biomass, 'biomass'), metricItem(lead.glucose, 'glucose')],
      total: 2,
      limit: 200,
      offset: 0,
    });
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.pathname).toBe('/analytics/compare'));
    expect(router.history.length).toBe(1);
    const destination = new URL(router.state.location.href, 'https://fermplot.test');
    expect(destination.searchParams.get('runs')).toBe(runIds.join(','));
    expect(destination.searchParams.get('metrics')).toBe('glucose,biomass');
    const [first, second] = api.requestsTo('get', '/api/artifacts');
    expect(first.query.get('kind')).toBe('timeseries:v1');
    expect(second.query.get('cursor')).toBe('next');
    expect(api.lastRequest('get', '/api/artifacts/{artifact_id}').pathParams).toEqual({
      artifact_id: lead.id,
    });
    expect(signIn).toHaveBeenCalledWith(principal);
    expect(api.requestsTo('post', '/api/auth/demo')).toHaveLength(1);
  });

  it('goes to the runs when the workspace has no overlay', async () => {
    api.on('get', '/api/artifacts', page([]));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(router.history.length).toBe(1);
    expect(api.requestsTo('get', '/api/artifacts/{artifact_id}')).toEqual([]);
  });

  it('goes to the runs when the overlay holds a single run', async () => {
    api.on('get', '/api/artifacts', page([artifactRead({ id: lead.id })]));
    api.on('get', '/api/artifacts/{artifact_id}', overlay(lead.id, runIds.slice(0, 1), null));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
  });

  it('goes to the runs when the artifacts cannot be read', async () => {
    api.on('get', '/api/artifacts', refusal(503, 'Service Unavailable'));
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
    expect(api.requests).toEqual([]);
    expect(signIn).not.toHaveBeenCalled();
  });

  it('waits for the current identity before starting the demo', async () => {
    signedInAs = { signIn, principal: null, isLoading: true };
    const { rerender } = await renderAt('/demo', <DemoEntry />, { auth: () => signedInAs });
    expect(api.requests).toEqual([]);

    signedInAs = { signIn, principal: null };
    rerender(<DemoEntry />);

    await waitFor(() => expect(signIn).toHaveBeenCalledWith(principal));
    expect(api.requestsTo('post', '/api/auth/demo')).toHaveLength(1);
  });

  it('sends a user the server reports as signed in to the app', async () => {
    api.on('post', '/api/auth/demo', refusal(409, 'Conflict'));
    const { router } = await renderAt('/demo', <DemoEntry />, { auth: signedInAs });

    await waitFor(() => expect(router.state.location.href).toBe('/runs'));
    expect(signIn).not.toHaveBeenCalled();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it.each([
    [404, 'Not Found'],
    [503, 'Service Unavailable'],
  ])('says the demo is unavailable on %i and links onward', async (status, text) => {
    api.on('post', '/api/auth/demo', refusal(status, text));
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
