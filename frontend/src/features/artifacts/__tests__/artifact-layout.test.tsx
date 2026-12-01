import { screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { flaggedSeriesFixture } from '@/__tests__/artifact-fixtures';
import {
  artifactRead,
  freshness,
  ids,
  materializationRead,
  versionedDetail,
} from '@/__tests__/fixtures/artifact-test-fixtures';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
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
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/artifacts')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'technician' } },
    isSwitching: false,
  }),
}));
vi.mock('../components/artifact-chart-canvas', () => ({
  default: ({ width }: { width: number }) => <div data-testid="chart">{width}</div>,
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(artifactsAPI.get).mockResolvedValue(
    versionedDetail({
      artifact: artifactRead({
        freshness: freshness({ data_state: 'stale', reasons: ['catalogue_changed'] }),
      }),
    })
  );
  vi.mocked(artifactsAPI.versions).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
  vi.mocked(artifactsAPI.requests).mockResolvedValue({
    schema_version: 1,
    items: [],
    next_cursor: null,
  });
});

describe('artifact detail layout', () => {
  it('keeps the evidence, its numbers and its provenance reachable', async () => {
    await renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
      url: `/artifacts/${ids.artifact}`,
    });

    expect(await screen.findByTestId('chart')).toBeInTheDocument();
    const table = screen.getByRole('table');
    expect(within(table).getAllByRole('row').length).toBeGreaterThan(1);
    expect(screen.getByRole('region', { name: 'Provenance' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Results' })).toBeInTheDocument();
  });

  it('scrolls the wide table inside its own container rather than the page', async () => {
    await renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
      url: `/artifacts/${ids.artifact}`,
    });
    await screen.findByTestId('chart');

    const table = screen.getByRole('table');
    const scroller = table.closest('.overflow-x-auto');
    expect(scroller).not.toBeNull();
  });
});

describe.each(['light', 'dark'] as const)('artifact detail in the %s theme', (initialTheme) => {
  it('states every status in words and a glyph, never in colour alone', async () => {
    vi.mocked(artifactsAPI.get).mockResolvedValue(
      versionedDetail({
        artifact: artifactRead({
          freshness: freshness({ data_state: 'stale', reasons: ['catalogue_changed'] }),
        }),
        head_materialization: materializationRead({ payload: flaggedSeriesFixture() }),
      })
    );
    await renderWithProviders(<ArtifactDetailView artifactId={ids.artifact} />, {
      initialTheme,
      url: `/artifacts/${ids.artifact}`,
    });
    await screen.findByTestId('chart');

    expect(screen.getByTitle('Data changed: the unit catalog changed')).toHaveTextContent(
      'Data changed'
    );

    const qualityCell = within(screen.getByRole('table')).getAllByText('Suspect')[0];
    expect(qualityCell).toBeInTheDocument();
    expect(qualityCell.parentElement?.textContent).toContain('!');
    expect(within(screen.getByRole('table')).queryByText('Good')).not.toBeInTheDocument();
  });
});
