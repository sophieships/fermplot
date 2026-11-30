import { QueryClientProvider } from '@tanstack/react-query';
import { act, renderHook } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { experimentFixture } from '@/__tests__/fixtures/experiment';
import { responseSaveReceipt as receipt, responseDefinition } from '@/__tests__/fixtures/response';
import { createTestQueryClient } from '@/__tests__/query-client';
import type {
  experimentResponsesAPI,
  ResponsePage,
} from '@/lib/api/endpoints/experiment-responses';
import { experimentsAPI } from '@/lib/api/endpoints/experiments';
import type { ResponseBatch } from '@/lib/validation/experiment-responses.schema';
import { useStudyCommand } from '../hooks/use-study-command';
import { ids } from './study-results-fixtures';

vi.mock('@/providers/auth-provider', () => import('@/__tests__/auth-provider-mock'));
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({ experimentsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/experiments')
    >
);

const id = ids.experiment;
const save = vi.fn<typeof experimentResponsesAPI.save>();
const readLatest = async () => ({
  etag: `"experiment:${id}:1"`,
  data: { responses: [responseDefinition()], total: 1, limit: 20, offset: 0 },
});

beforeEach(() => {
  save.mockReset();
  save.mockResolvedValue(receipt);
  vi.mocked(experimentsAPI.get).mockResolvedValue(experimentFixture({ id, record_revision: '1' }));
});

function setupCommand() {
  const client = createTestQueryClient();
  return renderHook(
    () =>
      useStudyCommand<ResponsePage, ResponseBatch>({
        experimentId: id,
        write: (body, key, etag, signal) => save(id, body, key, etag, { signal }),
        readLatest,
        onDenied: vi.fn(),
      }),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    }
  );
}

it('sends one batch when the same render submits twice', async () => {
  let resolve!: (value: typeof receipt) => void;
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        resolve = done;
      })
  );
  const { result } = setupCommand();
  const submit = result.current.submit;
  const body: ResponseBatch = { responses: [{ id: ids.response, objective: 'minimize' }] };
  let submission!: Promise<unknown>;
  act(() => {
    submission = submit(body, `"experiment:${id}:1"`, ['Peak titer']);
    void submit(body, `"experiment:${id}:1"`, ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(1);
  await act(async () => {
    resolve(receipt);
    await submission;
  });
});

it('allows a corrected batch after refusing an oversized body locally', async () => {
  const { result } = setupCommand();
  await act(async () => {
    await result.current.submit(
      { responses: [{ id: ids.response, label: 'x'.repeat(4 * 1024 * 1024) }] },
      'revision',
      ['Peak titer']
    );
  });
  expect(save).not.toHaveBeenCalled();
  expect(result.current.error).toContain('4 MiB');
  await act(async () => {
    await result.current.submit({ responses: [{ id: ids.response, label: 'Titer' }] }, 'revision', [
      'Peak titer',
    ]);
  });
  expect(save).toHaveBeenCalledTimes(1);
  expect(result.current.saved).toBe(true);
});

it('keeps a recovered request active when the closed request settles late', async () => {
  let finishClosed!: (value: typeof receipt) => void;
  let finishRecovered!: (value: typeof receipt) => void;
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        finishClosed = done;
      })
  );
  save.mockImplementationOnce(
    () =>
      new Promise((done) => {
        finishRecovered = done;
      })
  );
  const { result } = setupCommand();
  const body: ResponseBatch = { responses: [{ id: ids.response, objective: 'minimize' }] };
  let closed!: Promise<unknown>;
  let recovered!: Promise<unknown>;
  act(() => {
    closed = result.current.submit(body, 'revision', ['Peak titer']);
    result.current.close();
    recovered = result.current.submit(body, 'revision', ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(2);
  expect(save.mock.calls[1].slice(0, 4)).toEqual(save.mock.calls[0].slice(0, 4));
  await act(async () => {
    finishClosed(receipt);
    await closed;
  });
  expect(result.current.busy).toBe(true);
  await act(async () => {
    await result.current.submit(body, 'revision', ['Peak titer']);
  });
  expect(save).toHaveBeenCalledTimes(2);
  await act(async () => {
    finishRecovered(receipt);
    await recovered;
  });
  expect(result.current.saved).toBe(true);
});
