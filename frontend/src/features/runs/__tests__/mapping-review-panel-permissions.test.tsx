import { screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { jsonResponse } from '@/__tests__/json-response';
import { requestUrl } from '@/__tests__/request-url';
import { metricMapping as mapping, renderWithProviders } from '@/__tests__/test-utils';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { MappingReviewPanel } from '../components/mapping-review-panel';

const auth = vi.hoisted(() => ({ role: 'technician' }));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: auth.role } },
  }),
}));

afterEach(() => vi.unstubAllGlobals());

it.each(['viewer', 'technician'])('shows mapping edit permissions for a %s', async (role) => {
  auth.role = role;
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const { path } = requestUrl(input);
    if (path.endsWith('/metric-mappings')) {
      return jsonResponse({
        mappings: [mapping],
        total: 1,
        limit: 100,
        offset: 0,
        has_more: false,
      });
    }
    if (path.endsWith('/metrics/od_600')) return jsonResponse(metricFixture('od_600', 'OD 600'));
    if (path.endsWith('/units')) return jsonResponse([]);
    throw new Error(`Unexpected request to ${path}`);
  });
  await renderWithProviders(<MappingReviewPanel runId={mapping.run_id} />);

  const metric = await screen.findByRole('button', { name: 'Metric for OD 600 (AU)' });
  const confirm = screen.getByRole('button', { name: 'Confirm' });
  if (role === 'viewer') {
    expect(metric).toBeDisabled();
    expect(confirm).toBeDisabled();
    expect(
      screen.getByText('Reviewing metric mappings needs the technician role in this workspace.')
    ).toBeVisible();
  } else {
    expect(metric).toBeEnabled();
    expect(confirm).toBeEnabled();
  }
});
