import { render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { CapabilityGate } from '../capability-gate';

const capabilities = vi.hoisted(() => ({ error: null as Error | null, loading: false, enabled: new Set<string>() }));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    isLoading: capabilities.loading,
    error: capabilities.error,
    enabled: (capability: string) => capabilities.enabled.has(capability),
  }),
}));

beforeEach(() => {
  capabilities.loading = false;
  capabilities.error = null;
  capabilities.enabled = new Set();
});

it('renders the page only while its capability is enabled', () => {
  capabilities.enabled = new Set(['artifacts']);
  render(
    <CapabilityGate capability="artifacts">
      <p>Artifact list</p>
    </CapabilityGate>
  );
  expect(screen.getByText('Artifact list')).toBeInTheDocument();
  expect(screen.queryByTestId('capability-unavailable')).toBeNull();
});

it('replaces the page with the shared notice when the capability is off', () => {
  capabilities.enabled = new Set(['planning']);
  render(
    <CapabilityGate capability="agent_access">
      <p>Credential list</p>
    </CapabilityGate>
  );
  expect(screen.queryByText('Credential list')).toBeNull();
  const notice = screen.getByTestId('capability-unavailable');
  expect(notice).toHaveTextContent('Agent credentials are not available in this workspace');
  expect(notice).toHaveTextContent('capability_unavailable · agent_access');
});

it('shows neither the page nor the notice before the projection has answered', () => {
  capabilities.loading = true;
  const { container } = render(
    <CapabilityGate capability="artifacts">
      <p>Artifact list</p>
    </CapabilityGate>
  );
  expect(screen.queryByText('Artifact list')).toBeNull();
  expect(screen.queryByTestId('capability-unavailable')).toBeNull();
  expect(container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
});

it('withdraws an enabled page when discovery errors', () => {
  capabilities.enabled = new Set(['artifacts']);
  const page = <CapabilityGate capability="artifacts"><p>Private artifacts</p></CapabilityGate>;
  const view = render(page);
  expect(screen.getByText('Private artifacts')).toBeInTheDocument();
  capabilities.error = new Error('Discovery unavailable');
  view.rerender(<CapabilityGate capability="artifacts"><p>Private artifacts</p></CapabilityGate>);
  expect(screen.queryByText('Private artifacts')).toBeNull();
  expect(screen.getByTestId('capability-unavailable')).toBeInTheDocument();
});


it.each(['loading', 'error', 'off'] as const)('closes Reports while discovery is %s', (state) => {
  capabilities.enabled = new Set(state === 'off' ? [] : ['reports']);
  capabilities.loading = state === 'loading';
  capabilities.error = state === 'error' ? new Error('Unavailable') : null;
  const view = render(<CapabilityGate capability="reports"><p>Private report edition</p></CapabilityGate>);
  expect(screen.queryByText('Private report edition')).toBeNull();
  if (state === 'loading') expect(view.container.querySelector('[data-slot="skeleton"]')).not.toBeNull();
  else expect(screen.getByTestId('capability-unavailable')).toHaveTextContent('Reports are not available in this workspace');
});

it.each([
  ['planning', 'Experiments are not available in this workspace'],
  ['responses', 'Experiment responses are not available in this workspace'],
  ['screening', 'Screening imports are not available in this workspace'],
] as const)('names the %s surface in a sentence that agrees with it', (capability, title) => {
  render(<CapabilityGate capability={capability}><p>Private page</p></CapabilityGate>);
  expect(screen.getByTestId('capability-unavailable')).toHaveTextContent(title);
});
