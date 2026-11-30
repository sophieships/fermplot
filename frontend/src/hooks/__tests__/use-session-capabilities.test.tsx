import { focusManager, QueryClientProvider } from '@tanstack/react-query';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactNode } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { CapabilityGate } from '@/components/capability-gate';
import { capabilitiesAPI } from '@/lib/api/endpoints/capabilities';
import { APIError } from '@/lib/api/errors';
import type { SessionCapabilities } from '@/lib/validation/capabilities.schema';
import { useSessionCapabilities } from '../use-session-capabilities';

const auth = vi.hoisted(() => ({
  workspaceId: 'ffffffff-1111-4222-8333-444444444444',
  switching: false,
  role: 'scientist',
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: { active_workspace: { id: auth.workspaceId, role: auth.role } },
    scopeKey: `person:${auth.workspaceId}`,
    isSwitching: auth.switching,
  }),
}));
vi.mock(
  '@/lib/api/endpoints/capabilities',
  () =>
    ({ capabilitiesAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/capabilities')
    >
);
function payload(enabled = true): SessionCapabilities {
  const unavailable = { enabled: false, operations: [] };
  return {
    schema_version: 1,
    schema_digest: 'a'.repeat(64),
    workspace_id: auth.workspaceId,
    context_required: false,
    limits: {},
    delegated: null,
    capabilities: {
      planning: { enabled, operations: ['experiments.read', 'experiments.create'] },
      responses: { enabled, operations: enabled ? ['responses.read', 'responses.write'] : [] },
      artifacts: unavailable,
      reports: unavailable,
      agent_access: unavailable,
    },
  };
}
function setup() {
  const client = createTestQueryClient();
  return renderHook(() => useSessionCapabilities(), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}
beforeEach(() => {
  auth.workspaceId = 'ffffffff-1111-4222-8333-444444444444';
  auth.switching = false;
  auth.role = 'scientist';
  vi.mocked(capabilitiesAPI.get).mockReset().mockResolvedValue(payload());
});
it('offers response operations only while the responses capability is enabled', async () => {
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(payload(false));
  const { result } = setup();
  await waitFor(() => expect(result.current.can('experiments.read')).toBe(true));
  expect(result.current.can('responses.read')).toBe(false);
  expect(result.current.can('responses.write')).toBe(false);
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(payload());
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.can('responses.read')).toBe(true));
  expect(result.current.can('responses.write')).toBe(true);
  expect(result.current.can('responses.recompute')).toBe(false);
});
it('permits only advertised operations and retains reads with planning disabled', async () => {
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(payload(false));
  const { result } = setup();
  await waitFor(() => expect(result.current.can('experiments.read')).toBe(true));
  expect(result.current.can('experiments.create')).toBe(false);
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(payload());
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(true));
  expect(result.current.can('experiments.bind')).toBe(false);
});
it('withdraws a cached write grant when capability refresh fails', async () => {
  const { result } = setup();
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(true));
  vi.mocked(capabilitiesAPI.get).mockRejectedValue(new Error('Unavailable'));
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(false));
  expect(result.current.writeUnavailableReason).toContain('could not be verified');
  expect(result.current.retains('experiments.create')).toBe(true);
  vi.mocked(capabilitiesAPI.get).mockRejectedValue(new APIError(404, 'Not found'));
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.retains('experiments.create')).toBe(false));
});
it('clears writes while switching and rejects capability data for the old workspace', async () => {
  const { result, rerender } = setup();
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(true));
  auth.switching = true;
  rerender();
  expect(result.current.can('experiments.create')).toBe(false);
  expect(result.current.isLoading).toBe(true);
  auth.workspaceId = 'eeeeeeee-1111-4222-8333-444444444444';
  auth.switching = false;
  rerender();
  await waitFor(() => expect(result.current.isLoading).toBe(false));
  expect(result.current.can('experiments.create')).toBe(false);
});
it('reports the technician capability grants only as the projection says', async () => {
  auth.role = 'technician';
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(
    sessionCapabilities({
      workspaceId: auth.workspaceId,
      capabilities: {
        planning: { enabled: true, operations: ['experiments.read', 'experiments.export'] },
        artifacts: {
          enabled: true,
          operations: ['artifacts.create', 'boards.update', 'templates.instantiate'],
        },
      },
    })
  );
  const { result } = setup();
  await waitFor(() => expect(result.current.enabled('artifacts')).toBe(true));
  expect(result.current.enabled('planning')).toBe(true);
  expect(result.current.enabled('agent_access')).toBe(false);
  expect(result.current.can('artifacts.create')).toBe(true);
  expect(result.current.can('boards.update')).toBe(true);
  expect(result.current.can('templates.instantiate')).toBe(true);
  expect(result.current.can('experiments.create')).toBe(false);
});
it('keeps the saved graph readable without giving an admin unadvertised writes', async () => {
  auth.role = 'admin';
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(
    sessionCapabilities({ workspaceId: auth.workspaceId })
  );
  const { result } = setup();
  await waitFor(() => expect(result.current.can('artifacts.read')).toBe(true));
  expect(result.current.enabled('artifacts')).toBe(false);
  expect(result.current.can('boards.read')).toBe(true);
  expect(result.current.can('templates.preview')).toBe(true);
  expect(result.current.can('artifacts.create')).toBe(false);
  expect(result.current.can('boards.archive')).toBe(false);
});

it('uses the Reports capability for publication grants and withdraws them on discovery failure', async () => {
  vi.mocked(capabilitiesAPI.get).mockResolvedValue(
    sessionCapabilities({
      workspaceId: auth.workspaceId,
      capabilities: {
        reports: { enabled: true, operations: ['reports.read', 'reports.publish'] },
      },
    })
  );
  const { result } = setup();
  await waitFor(() => expect(result.current.can('reports.publish')).toBe(true));
  expect(result.current.can('artifacts.create')).toBe(false);
  vi.mocked(capabilitiesAPI.get).mockRejectedValue(new Error('Discovery failed'));
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.can('reports.publish')).toBe(false));
});

function artifacts(enabled: boolean) {
  return sessionCapabilities({
    workspaceId: auth.workspaceId,
    capabilities: { artifacts: { enabled, operations: ['artifacts.read', 'boards.update'] } },
  });
}

async function typeDraftThenRefocus(refetch: () => void) {
  vi.mocked(capabilitiesAPI.get).mockReset().mockResolvedValueOnce(artifacts(true));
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
  [
    'withdraws the capability',
    () => vi.mocked(capabilitiesAPI.get).mockResolvedValueOnce(artifacts(false)),
  ],
  [
    'refuses the session',
    () => vi.mocked(capabilitiesAPI.get).mockRejectedValueOnce(new APIError(403, 'Forbidden')),
  ],
])('hides the page when the refetch %s', async (_answer, refetch) => {
  await typeDraftThenRefocus(refetch);
  expect(await screen.findByTestId('capability-unavailable')).toBeInTheDocument();
  expect(screen.queryByLabelText('Board note')).toBeNull();
});
