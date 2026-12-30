import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { deferredReply, stubApiFetch } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import { sessionCapabilities } from '@/__tests__/session-capabilities-fixture';
import type { SessionCapabilities } from '@/lib/api/endpoints/capabilities';
import type { SwitchableCapability } from '@/lib/validation/capabilities.schema';
import { CapabilityGate } from '../capability-gate';

const workspaceId = 'ffffffff-1111-4222-8333-444444444444';
const off = { enabled: false, operations: [] };

function renderGate(capability: SwitchableCapability, page: string) {
  return render(
    <CapabilityGate capability={capability}>
      <p>{page}</p>
    </CapabilityGate>,
    { wrapper: testQueryWrapper(undefined, { workspaceId }) }
  );
}

function answerCapabilities(enabled: SwitchableCapability[] = []) {
  const capabilities: Partial<SessionCapabilities['capabilities']> = {
    artifacts: off,
    reports: off,
    agent_access: off,
  };
  for (const name of enabled) capabilities[name] = { enabled: true, operations: [] };
  const api = stubApiFetch();
  api.on('get', '/api/capabilities', sessionCapabilities({ workspaceId, capabilities }));
  return api;
}

it('renders the page only while its capability is enabled', async () => {
  const api = answerCapabilities(['artifacts']);
  renderGate('artifacts', 'Artifact list');
  expect(await screen.findByText('Artifact list')).toBeInTheDocument();
  expect(screen.queryByTestId('capability-unavailable')).toBeNull();
  expect(api.lastRequest('get', '/api/capabilities').headers.get('X-Workspace-ID')).toBe(
    workspaceId
  );
});

it('replaces the page with the shared notice when the capability is off', async () => {
  answerCapabilities(['artifacts', 'reports']);
  renderGate('agent_access', 'Credential list');
  const notice = await screen.findByTestId('capability-unavailable');
  expect(screen.queryByText('Credential list')).toBeNull();
  expect(notice).toHaveTextContent('Agent credentials are not available in this workspace');
  expect(notice).toHaveTextContent('capability_unavailable · agent_access');
});

it.each([
  ['artifacts', 'Artifact list'],
  ['reports', 'Private report edition'],
] as const)(
  'shows neither the %s page nor the notice before the projection has answered',
  async (capability, page) => {
    const answer = deferredReply<SessionCapabilities>();
    stubApiFetch().on('get', '/api/capabilities', answer.promise);
    const { container } = renderGate(capability, page);
    expect(screen.queryByText(page)).toBeNull();
    expect(screen.queryByTestId('capability-unavailable')).toBeNull();
    expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();

    answer.resolve(
      sessionCapabilities({
        workspaceId,
        capabilities: { [capability]: { enabled: true, operations: [] } },
      })
    );
    expect(await screen.findByText(page)).toBeInTheDocument();
  }
);

it('closes Reports while discovery says it is off', async () => {
  answerCapabilities(['artifacts']);
  renderGate('reports', 'Private report edition');
  expect(await screen.findByTestId('capability-unavailable')).toHaveTextContent(
    'Reports are not available in this workspace'
  );
  expect(screen.queryByText('Private report edition')).toBeNull();
});
