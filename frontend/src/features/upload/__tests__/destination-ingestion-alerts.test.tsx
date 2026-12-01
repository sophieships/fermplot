import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../components/file-upload';
import {
  access,
  boundUnitId,
  chooseUnitDestination,
  experiment,
  job,
  receipt,
  runId,
  selectFile,
  studyServer,
  unit,
  unitId,
} from './destination-fixtures';

const mocks = vi.hoisted(() => ({
  ingestionGet: vi.fn(),
  toDestination: vi.fn(),
  inferFileKind: vi.fn(),
  experimentList: vi.fn(),
  experimentGet: vi.fn(),
  units: vi.fn(),
}));

vi.mock(
  '@/lib/api',
  () =>
    ({
      apiClient: {
        get: vi.fn().mockResolvedValue({ timezone: 'UTC' }),
        post: vi.fn(),
        upload: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get: mocks.ingestionGet, retry: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: {
        limits: vi.fn(),
        toDestination: mocks.toDestination,
        plain: vi.fn(),
        inferFileKind: mocks.inferFileKind,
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

async function uploadIntoUnit(): Promise<void> {
  const client = createTestQueryClient();
  await renderAt(
    '/',
    <QueryClientProvider client={client}>
      <FileUpload scopeKey="user:workspace" destinationAccess={access} />
    </QueryClientProvider>
  );
  await chooseUnitDestination();
  await selectFile();
  vi.useFakeTimers();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
  });
  await act(async () => vi.advanceTimersByTimeAsync(1000));
}

beforeEach(() => {
  vi.clearAllMocks();
  serveStudy(experiment(), [unit(unitId), unit(boundUnitId, { current_run_id: runId })]);
  mocks.toDestination.mockResolvedValue(receipt());
  mocks.inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  mocks.ingestionGet.mockResolvedValue(job('pending'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('FileUpload ingestion alerts for a planned unit', () => {
  it('shows only the queued notice while the job is pending', async () => {
    await uploadIntoUnit();

    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.queryByText('Status unavailable')).toBeNull();
    expect(screen.queryByText('Ingestion could not be completed')).toBeNull();
    expect(screen.queryByTestId('destination-unconfirmed')).toBeNull();
    expect(screen.queryByTestId('destination-bound')).toBeNull();
  });

  it('says the status is unavailable when the job cannot be read', async () => {
    mocks.ingestionGet.mockRejectedValue(new APIError(503, 'Unavailable'));

    await uploadIntoUnit();

    expect(screen.getByText('Status unavailable')).toBeInTheDocument();
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
  });

  it('replaces the queued notice with the binding and its metric resolution', async () => {
    const finished = job('completed');
    if (!finished.result) throw new Error('completed job fixture has no result');
    const resolution_status = { ...finished.result.resolution_status, auto_created: ['Glucose'] };
    mocks.ingestionGet.mockResolvedValue({
      ...finished,
      result: { ...finished.result, resolution_status },
    });

    await uploadIntoUnit();

    expect(screen.getByTestId('destination-bound')).toHaveTextContent('Auto-created: Glucose');
    expect(screen.queryByText('Upload queued')).toBeNull();
    expect(screen.queryByTestId('destination-unconfirmed')).toBeNull();
  });

  it('says the binding is unconfirmed when the finished job reports none', async () => {
    const finished = job('completed');
    if (!finished.result) throw new Error('completed job fixture has no result');
    mocks.ingestionGet.mockResolvedValue({
      ...finished,
      result: { ...finished.result, destination: undefined },
    });

    await uploadIntoUnit();

    expect(screen.getByText('Ingestion finished without a reported binding')).toBeInTheDocument();
    expect(screen.queryByTestId('destination-bound')).toBeNull();
    expect(screen.queryByText('Upload queued')).toBeNull();
  });
});
