import { screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderWithProviders } from '@/features/runs/__tests__/test-utils';
import { experimentActionsAPI } from '@/lib/api/endpoints/experiment-actions';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { experimentResponsesAPI } from '@/lib/api/endpoints/experiment-responses';
import { studyResultsAPI } from '@/lib/api/endpoints/study-results';
import { StudyResults } from '../components/study-results';
import { experiment, ids, study } from './study-results-fixtures';

vi.mock(
  '@/lib/api/endpoints/study-results',
  () =>
    ({
      studyResultsAPI: { matrix: vi.fn(), summary: vi.fn(), exportMatrix: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/study-results')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-responses',
  () =>
    ({
      experimentResponsesAPI: {
        list: vi.fn(),
        jobs: vi.fn(),
        job: vi.fn(),
        cancelJob: vi.fn(),
        recompute: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-responses')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-actions',
  () =>
    ({
      experimentActionsAPI: { references: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-actions')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { factors: vi.fn(), catalogUnits: vi.fn().mockResolvedValue([]) },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => true,
    retains: () => true,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { id: 'w', role: 'scientist' } },
  }),
}));

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(experimentResponsesAPI.list).mockResolvedValue({
    data: { responses: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentResponsesAPI.jobs).mockResolvedValue({
    jobs: [],
    total: 0,
    limit: 50,
    offset: 0,
  });
  vi.mocked(experimentActionsAPI.references).mockResolvedValue({
    data: { references: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue({
    data: { factors: [], total: 0, limit: 20, offset: 0 },
    etag: `"experiment:${ids.experiment}:7"`,
  });
});

it('offers Save as artifact for a selection a definition can express', async () => {
  vi.mocked(studyResultsAPI.matrix).mockResolvedValue(study());
  await renderWithProviders(<StudyResults experiment={experiment} active />);

  expect(await screen.findByRole('button', { name: 'Save as artifact' })).toBeEnabled();
  expect(
    screen.queryByText(
      'This table uses a setting this version of the page cannot save. Reload the page to save it as an artifact.'
    )
  ).toBeNull();
});

it.each(['__proto__', 'descending_nulls_last'])(
  'keeps Save as artifact unavailable for the sort direction %s',
  async (direction) => {
    const result = study();
    Reflect.set(result.selection, 'sort', { kind: 'run_name', direction });
    vi.mocked(studyResultsAPI.matrix).mockResolvedValue(result);
    await renderWithProviders(<StudyResults experiment={experiment} active />);

    expect(
      await screen.findByText(
        'This table uses a setting this version of the page cannot save. Reload the page to save it as an artifact.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save as artifact' })).toBeDisabled();
  }
);
