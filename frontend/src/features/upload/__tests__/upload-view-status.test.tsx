import { QueryClientProvider } from '@tanstack/react-query';
import { screen } from '@testing-library/react';
import { useEffect } from 'react';
import { expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import UploadView from '../upload-view';

const state = vi.hoisted(() => ({ outcomeUnavailable: false }));

vi.mock('@/features/upload/components/file-upload', () => ({
  FILE_BROWSE_INPUT_ID: 'file-browse-input',
  default: function FileUploadDouble({
    onStatusUnavailableChange,
  }: {
    onStatusUnavailableChange?: (unavailable: boolean) => void;
  }) {
    useEffect(() => {
      onStatusUnavailableChange?.(state.outcomeUnavailable);
    }, [onStatusUnavailableChange]);
    return <p>Upload form</p>;
  },
}));
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: {
        limits: vi.fn(() => new Promise<never>(() => {})),
        inferFileKind: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: {
        list: vi
          .fn()
          .mockResolvedValue({ jobs: [], total: 0, limit: 200, offset: 0, has_more: false }),
        listForRun: vi.fn(),
        get: vi.fn(),
        retry: vi.fn(),
        reprocess: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock('../hooks/use-ingestion-jobs', () => ({
  useIngestionJobs: () => ({
    data: undefined,
    isPending: false,
    isError: true,
    error: new Error('Ingestions unreachable'),
    refetch: vi.fn(),
    retry: vi.fn(),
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
    principal: { active_workspace: { id: 'w', role: 'technician' } },
  }),
}));

async function renderView() {
  const client = createTestQueryClient();
  await renderAt(
    '/upload',
    <QueryClientProvider client={client}>
      <UploadView />
    </QueryClientProvider>
  );
  await screen.findByText('Upload form');
}

it('shows the recent uploads failure when the upload outcome status is readable', async () => {
  state.outcomeUnavailable = false;
  await renderView();

  expect(screen.getByText('Ingestions unreachable')).toBeInTheDocument();
});

it('leaves recent uploads empty while the upload outcome already reports status unavailable', async () => {
  state.outcomeUnavailable = true;
  await renderView();

  expect(screen.queryByText('Ingestions unreachable')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
});
