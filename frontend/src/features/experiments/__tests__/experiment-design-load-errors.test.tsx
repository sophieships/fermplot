import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { testQueryWrapper } from '@/__tests__/query-client';
import { experimentDesignAPI } from '@/lib/api/endpoints/experiment-design';
import { DesignFactorsPanel } from '../components/design-factors-panel';
import { id, snapshot } from './experiment-design-fixtures';

vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: {
        factors: vi.fn(),
        catalogUnits: vi.fn(),
        save: vi.fn(),
        units: vi.fn(),
        conditions: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'person:workspace',
    principal: { active_workspace: { role: 'scientist' } },
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({ can: () => true, retains: () => true }),
}));

beforeEach(() => {
  for (const method of Object.values(experimentDesignAPI)) vi.mocked(method).mockReset();
  vi.mocked(experimentDesignAPI.catalogUnits).mockResolvedValue([]);
});

it('shows the failed factor read and refetches it on Retry', async () => {
  const user = userEvent.setup();
  vi.mocked(experimentDesignAPI.factors).mockRejectedValue(new Error('connection reset'));
  await renderAt('/', <DesignFactorsPanel experimentId={id} active readOnlyReason={null} />, {
    wrapper: testQueryWrapper(),
  });
  expect(await screen.findByText('connection reset')).toBeVisible();
  vi.mocked(experimentDesignAPI.factors).mockResolvedValue(snapshot);
  await user.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('button', { name: 'Add factor' })).toBeVisible();
  expect(screen.queryByText('connection reset')).toBeNull();
});
