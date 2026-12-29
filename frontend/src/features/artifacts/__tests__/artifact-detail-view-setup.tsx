import { afterEach, beforeEach, vi } from 'vitest';
import { type ApiFetchStub, stubApiFetch } from '@/__tests__/fetch-stub';
import { ids, versionedDetail, versionRead } from '@/__tests__/fixtures/artifact-test-fixtures';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { sessionStore } from '@/__tests__/session-storage';
import { renderApp } from '@/__tests__/test-app';
import type { TestUser } from '@/__tests__/test-auth';
import type { ArtifactDetail, ArtifactRequestRead } from '@/lib/api/endpoints/artifacts';
import ArtifactDetailView from '../artifact-detail-view';
import {
  ARTIFACT,
  forArtifact,
  REQUESTS,
  requestPage,
  stubPickers,
  VERSIONS,
  versioned,
  versionPage,
} from './artifact-api-stub';

vi.mock('sonner', () => import('@/__tests__/toast-mock'));
vi.mock('@/features/artifacts/components/artifact-chart-canvas', () => ({
  default: ({ chart }: { chart: { metricName: string; series: { name: string }[] } }) => (
    <div data-testid="chart">
      {chart.metricName}
      <span data-testid="drawn-runs">{chart.series.map((series) => series.name).join(', ')}</span>
    </div>
  ),
}));

export let api: ApiFetchStub;

export const artifactReply = (overrides?: Partial<ArtifactDetail>) =>
  versioned(versionedDetail(overrides));

/** Answers artifact reads with each state in turn, then repeats the last. */
export function serveArtifact(
  first: Partial<ArtifactDetail> = {},
  ...later: Partial<ArtifactDetail>[]
) {
  api.on('get', ARTIFACT, forArtifact(artifactReply(first), ...later.map(artifactReply)));
}

export function serveJobs(...jobs: ArtifactRequestRead[]) {
  api.on('get', REQUESTS, forArtifact(requestPage(...jobs)));
}

beforeEach(() => {
  sessionStore();
  api = stubApiFetch();
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId: 'w' }));
  api.on(
    'get',
    VERSIONS,
    forArtifact(versionPage([versionRead(), versionRead({ id: ids.manifest, version_number: 1 })]))
  );
  stubPickers(api);
  serveArtifact();
  serveJobs();
});

afterEach(() => vi.useRealTimers());

export function render(role: TestUser['role'] = 'technician') {
  return renderApp(<ArtifactDetailView artifactId={ids.artifact} />, {
    auth: { role },
    url: `/artifacts/${ids.artifact}`,
  });
}
