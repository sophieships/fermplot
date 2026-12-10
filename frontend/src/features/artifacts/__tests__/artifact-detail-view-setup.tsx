import { afterEach, beforeEach, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { ids, versionedDetail, versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { sessionStore } from '@/__tests__/session-storage';
import { renderWithProviders } from '@/__tests__/test-utils';
import { artifactsAPI } from '@/lib/api/endpoints/artifacts';
import ArtifactDetailView from '../artifact-detail-view';

vi.mock(
  '@/lib/api/endpoints/artifacts',
  () =>
    ({
      artifactsAPI: {
        get: vi.fn(),
        versions: vi.fn(),
        requests: vi.fn(),
        refresh: vi.fn(),
        archive: vi.fn(),
        addVersion: vi.fn(),
        cancelRequest: vi.fn(),
        preview: vi.fn(),
        create: vi.fn(),
        list: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
const session = vi.hoisted(() => ({ role: 'technician' }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: session.role } },
    isSwitching: false,
  }),
}));
vi.mock('sonner', () => import('@/__tests__/toast-mock'));
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string; series: { name: string }[] } }) => (
    <div data-testid="chart">
      {chart.metricName}
      <span data-testid="drawn-runs">{chart.series.map((series) => series.name).join(', ')}</span>
    </div>
  ),
}));

export const artifacts = vi.mocked(artifactsAPI);
export const read = artifacts.get;

beforeEach(() => {
  vi.clearAllMocks();
  sessionStore();
  session.role = 'technician';
  read.mockResolvedValue(versionedDetail());
  artifacts.versions.mockResolvedValue({
    schema_version: 1,
    items: [versionRead(), versionRead({ id: ids.manifest, version_number: 1 })],
    next_cursor: null,
  });
  artifacts.requests.mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
});

afterEach(() => vi.useRealTimers());

export function render() {
  return renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
    url: `/artifacts/${ids.artifact}`,
  });
}

export { session };
