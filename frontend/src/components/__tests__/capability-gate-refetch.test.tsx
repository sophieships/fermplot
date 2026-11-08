import { focusManager, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { APIError } from '@/lib/api/errors';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { CapabilityGate } from '../capability-gate';

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { active_workspace: { id: workspaceId, role: 'scientist' } },
    scopeKey: `person:${workspaceId}`,
    isSwitching: false,
  }),
}));
vi.mock('@/lib/api/endpoints/capabilities', () => ({ capabilitiesAPI: { get: vi.fn() } }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/capabilities')>);

function artifacts(enabled: boolean) {
  return sessionCapabilities({
    workspaceId,
    capabilities: { artifacts: { enabled, operations: ['artifacts.read', 'boards.update'] } },
  });
}

async function typeDraftThenRefocus(refetch: () => void) {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <CapabilityGate capability="artifacts">
        <textarea aria-label="Board note" />
      </CapabilityGate>
    </QueryClientProvider>
  );
  await userEvent.type(await screen.findByLabelText('Board note'), 'unsaved draft');
  refetch();
  act(() => focusManager.setFocused(false));
  await act(async () => focusManager.setFocused(true));
  await vi.waitFor(() => expect(capabilitiesAPI.get).toHaveBeenCalledTimes(2));
}

beforeEach(() => {
  vi.mocked(capabilitiesAPI.get).mockReset().mockResolvedValueOnce(artifacts(true));
});
afterEach(() => focusManager.setFocused(undefined));

it('keeps the page and its draft when the focus refetch fails', async () => {
  await typeDraftThenRefocus(() =>
    vi.mocked(capabilitiesAPI.get).mockRejectedValueOnce(new APIError(503, 'Unavailable'))
  );
  await act(async () => {});
  expect(screen.getByLabelText('Board note')).toHaveValue('unsaved draft');
  expect(screen.queryByTestId('capability-unavailable')).toBeNull();
});

it.each([
  ['withdraws the capability', () => vi.mocked(capabilitiesAPI.get).mockResolvedValueOnce(artifacts(false))],
  ['refuses the session', () => vi.mocked(capabilitiesAPI.get).mockRejectedValueOnce(new APIError(403, 'Forbidden'))],
])('hides the page when the refetch %s', async (_answer, refetch) => {
  await typeDraftThenRefocus(refetch);
  expect(await screen.findByTestId('capability-unavailable')).toBeInTheDocument();
  expect(screen.queryByLabelText('Board note')).toBeNull();
});
