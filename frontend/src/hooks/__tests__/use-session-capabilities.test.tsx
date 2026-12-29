import { focusManager } from '@tanstack/react-query';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  type ApiFetchStub,
  inTurn,
  type Reply,
  refusal,
  stubApiFetch,
} from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import { CapabilityGate } from '@/components/capability-gate';
import type { SessionCapabilities } from '@/lib/api/endpoints/capabilities';
import { useSessionCapabilities } from '../use-session-capabilities';

const auth = {
  workspaceId: 'ffffffff-1111-4222-8333-444444444444',
  switching: false,
  role: 'scientist',
};
let api: ApiFetchStub;

function answer(reply: Reply<SessionCapabilities>) {
  api.on('get', '/api/capabilities', reply);
}

const signedInAs = () => ({
  role: auth.role,
  workspaceId: auth.workspaceId,
  scopeKey: `person:${auth.workspaceId}`,
  isSwitching: auth.switching,
});
function payload(): SessionCapabilities {
  const unavailable = { enabled: false, operations: [] };
  return {
    schema_version: 1,
    schema_digest: 'a'.repeat(64),
    workspace_id: auth.workspaceId,
    context_required: false,
    limits: {},
    delegated: null,
    capabilities: {
      planning: { enabled: true, operations: ['experiments.read', 'experiments.create'] },
      responses: { enabled: true, operations: ['responses.read', 'responses.write'] },
      artifacts: unavailable,
      reports: unavailable,
      agent_access: unavailable,
    },
  };
}
function setup() {
  return renderHook(() => useSessionCapabilities(), {
    wrapper: testQueryWrapper(undefined, signedInAs),
  });
}
beforeEach(() => {
  auth.workspaceId = 'ffffffff-1111-4222-8333-444444444444';
  auth.switching = false;
  auth.role = 'scientist';
  api = stubApiFetch();
  answer(payload());
});
it('withdraws a cached write grant when capability refresh fails', async () => {
  const { result } = setup();
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(true));
  answer(refusal(503, 'Unavailable'));
  await act(async () => {
    await result.current.refresh();
  });
  await waitFor(() => expect(result.current.can('experiments.create')).toBe(false));
  expect(result.current.writeUnavailableReason).toContain('could not be verified');
  expect(result.current.retains('experiments.create')).toBe(true);
  answer(refusal(404, 'Not found'));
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
  expect(
    api.requestsTo('get', '/api/capabilities').map(({ headers }) => headers.get('X-Workspace-ID'))
  ).toEqual(['ffffffff-1111-4222-8333-444444444444', auth.workspaceId]);
});
it('reports the technician capability grants only as the projection says', async () => {
  auth.role = 'technician';
  answer(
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
  expect(result.current.enabled('agent_access')).toBe(false);
  expect(result.current.can('artifacts.create')).toBe(true);
  expect(result.current.can('boards.update')).toBe(true);
  expect(result.current.can('templates.instantiate')).toBe(true);
  expect(result.current.can('experiments.create')).toBe(false);
});
it('keeps the saved graph readable without giving an admin unadvertised writes', async () => {
  auth.role = 'admin';
  answer(sessionCapabilities({ workspaceId: auth.workspaceId }));
  const { result } = setup();
  await waitFor(() => expect(result.current.can('artifacts.read')).toBe(true));
  expect(result.current.enabled('artifacts')).toBe(false);
  expect(result.current.can('boards.read')).toBe(true);
  expect(result.current.can('templates.preview')).toBe(true);
  expect(result.current.can('artifacts.create')).toBe(false);
  expect(result.current.can('boards.archive')).toBe(false);
});

it('uses the Reports capability for publication grants and withdraws them on discovery failure', async () => {
  answer(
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
  answer(refusal(500, 'Discovery failed'));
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

async function typeDraftThenRefocus(refetched: SessionCapabilities | Response) {
  answer(inTurn<SessionCapabilities>(artifacts(true), refetched));
  render(
    <CapabilityGate capability="artifacts">
      <textarea aria-label="Board note" />
    </CapabilityGate>,
    { wrapper: testQueryWrapper(undefined, signedInAs) }
  );
  await userEvent.type(await screen.findByLabelText('Board note'), 'unsaved draft');
  act(() => focusManager.setFocused(false));
  await act(async () => focusManager.setFocused(true));
  await vi.waitFor(() => expect(api.requestsTo('get', '/api/capabilities')).toHaveLength(2));
}

afterEach(() => focusManager.setFocused(undefined));

it('keeps the page and its draft when the focus refetch fails', async () => {
  await typeDraftThenRefocus(refusal(503, 'Unavailable'));
  await act(async () => {});
  expect(screen.getByLabelText('Board note')).toHaveValue('unsaved draft');
  expect(screen.queryByTestId('capability-unavailable')).toBeNull();
});

it.each([
  ['withdraws the capability', () => artifacts(false)],
  ['refuses the session', () => refusal(403, 'Forbidden')],
])('hides the page when the refetch %s', async (_answer, refetched) => {
  await typeDraftThenRefocus(refetched());
  expect(await screen.findByTestId('capability-unavailable')).toBeInTheDocument();
  expect(screen.queryByLabelText('Board note')).toBeNull();
});
