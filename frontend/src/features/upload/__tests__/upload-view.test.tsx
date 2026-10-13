import { createTestQueryClient } from '@/__tests__/query-client';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import UploadView from '../upload-view';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';

const state = vi.hoisted(() => ({ role: 'viewer' }));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/api', () => ({
  apiClient: { get: vi.fn().mockResolvedValue({ timezone: 'UTC' }), post: vi.fn(), upload: vi.fn() },
}) satisfies ApiModuleMock<typeof import('@/lib/api')>);
vi.mock('@/lib/api/endpoints/upload', () => ({
  uploadAPI: { limits: vi.fn(() => new Promise<never>(() => {})) },
}) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>);
vi.mock('@/features/data-library/hooks/use-ingestion-jobs', () => ({
  useIngestionJobs: () => ({
    data: { jobs: [] },
    isPending: false,
    isError: false,
    error: null,
    refetch: vi.fn(),
    isFetching: false,
  }),
}));
vi.mock('@/hooks/use-session-capabilities', () => ({
  useSessionCapabilities: () => ({
    can: () => false,
    retains: () => false,
    writeUnavailableReason: 'Planning changes are unavailable in this workspace.',
  }),
}));
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    scopeKey: 'user:workspace',
    principal: { active_workspace: { id: 'w', role: state.role } },
  }),
}));

function renderView() {
  const client = createTestQueryClient();
  return render(
    <QueryClientProvider client={client}>
      <UploadView />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.stubEnv('NEXT_PUBLIC_WORKSPACE_ENFORCEMENT_ENABLED', 'true');
});

afterEach(() => vi.unstubAllEnvs());

describe('upload page by workspace role', () => {
  it('disables file selection for a viewer and says why', () => {
    state.role = 'viewer';
    renderView();

    expect(screen.getByRole('button', { name: 'Browse for files' })).toBeDisabled();
    expect(
      screen.getByText("You can see this workspace's uploads but not upload files.")
    ).toBeInTheDocument();

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeDisabled();
  });

  it('lets a technician choose a file', () => {
    state.role = 'technician';
    renderView();

    const input = document.getElementById('file-browse-input') as HTMLInputElement;
    expect(input).toBeEnabled();
    fireEvent.change(input, {
      target: { files: [new File(['t'], 'data.csv', { type: 'text/csv' })] },
    });
    expect(screen.getByText('data.csv')).toBeInTheDocument();
  });
});
