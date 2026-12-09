import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../components/file-upload';
import {
  access,
  boundUnitId,
  experiment,
  runId,
  studyServer,
  unit,
  unitId,
} from './destination-fixtures';

const mocks = vi.hoisted(() => ({
  experimentList: vi.fn(),
  experimentGet: vi.fn(),
  units: vi.fn(),
}));

vi.mock(
  '@/lib/api/client',
  () =>
    ({
      apiClient: {
        get: vi.fn().mockResolvedValue({ timezone: 'UTC' }),
        post: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/client')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get: vi.fn(), retry: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: {
        limits: vi.fn(),
        toDestination: vi.fn(),
        plain: vi.fn(),
        inferFileKind: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: mocks.experimentList, get: mocks.experimentGet },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: mocks.units },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

const serveStudy = studyServer(mocks);

async function renderUpload(): Promise<void> {
  const client = createTestQueryClient();
  await renderAt(
    '/',
    <QueryClientProvider client={client}>
      <FileUpload scopeKey="user:workspace" destinationAccess={access} />
    </QueryClientProvider>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  serveStudy(experiment(), [unit(unitId), unit(boundUnitId, { current_run_id: runId })]);
});

describe('Planned unit destination load errors', () => {
  it('clears the destination when the context read is refused', async () => {
    mocks.experimentGet.mockRejectedValue(new APIError(404, 'Not Found'));
    await renderUpload();
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeChecked()
    );
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });

  it('keeps the destination and shows the failure when a non-API error carries a 404 status', async () => {
    mocks.experimentGet.mockRejectedValue(
      Object.assign(new Error('Proxy refused the request'), { status: 404 })
    );
    await renderUpload();
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    expect(await screen.findByText('Proxy refused the request')).toBeInTheDocument();
    expect(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    ).toBeChecked();
    expect(screen.getByRole('radio', { name: /Reactor A/ })).toBeChecked();

    mocks.experimentGet.mockResolvedValue(experiment());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('upload-destination-review')).toBeInTheDocument();
  });

  it('shows why the experiment list failed and loads it again on retry', async () => {
    const failure = new Error('Experiment list unavailable');
    mocks.experimentList.mockRejectedValueOnce(failure).mockRejectedValueOnce(failure);
    await renderUpload();
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );

    expect(await screen.findByText('Experiment list unavailable')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('radio', { name: /Glucose feed screen/ })).toBeInTheDocument();
  });

  it('shows why the planned units failed and loads them again on retry', async () => {
    const failure = new Error('Planned units unavailable');
    mocks.units.mockRejectedValueOnce(failure).mockRejectedValueOnce(failure);
    await renderUpload();
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));

    expect(await screen.findByText('Planned units unavailable')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('radio', { name: /Reactor A/ })).toBeInTheDocument();
  });
});
