import { useQuery } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { testQueryWrapper } from '@/__tests__/query-client';
import { APIError, isAPIError, NetworkError } from '@/lib/api/errors';
import { commandSignature } from '../use-command-replay';
import { useReceiptCommand } from '../use-receipt-command';

function mount(independentAttempts = false) {
  const queryKey = ['run', 'run-1'];
  const server = { name: 'Original' };
  const send = vi.fn<(name: string, key: string) => Promise<{ id: string }>>(async (name) => {
    server.name = name;
    return { id: 'run-1' };
  });
  const read = vi.fn(async () => server.name);
  const options = {
    invalidate: [queryKey],
    refusal: (failure: unknown) =>
      isAPIError(failure) && failure.status < 500 ? { error: 'Refused.' } : null,
    independentAttempts,
  };
  const { result } = renderHook(
    () => ({
      command: useReceiptCommand<{ id: string }>(options),
      name: useQuery({ queryKey, queryFn: read }).data,
    }),
    { wrapper: testQueryWrapper() }
  );
  return {
    result,
    server,
    read,
    send,
    keys: () => send.mock.calls.map(([, key]) => key),
    rename: (name: string) =>
      act(() =>
        result.current.command.run(commandSignature('run.update', { name }), (key) =>
          send(name, key)
        )
      ),
    loseResponse: () =>
      send.mockImplementationOnce(async (name) => {
        server.name = name;
        throw new NetworkError('Response lost');
      }),
  };
}

it('refetches after a later receipt and sends a fresh key for the first command', async () => {
  const view = mount();
  await waitFor(() => expect(view.result.current.name).toBe('Original'));
  view.loseResponse();
  await view.rename('X');
  expect(view.result.current.command.uncertain).toBe(true);

  await view.rename('Y');
  expect(view.result.current.name).toBe('Y');

  view.server.name = 'Restored elsewhere';
  await view.rename('X');
  expect(new Set(view.keys()).size).toBe(3);
});

it('keeps the earlier key when a different command is refused', async () => {
  const view = mount();
  view.loseResponse();
  view.send.mockRejectedValueOnce(new APIError(422, 'Unprocessable', {}));

  await view.rename('X');
  await view.rename('Y');
  expect(view.result.current.command.error).toBe('Refused.');
  await view.rename('X');
  const [first, refused, retried] = view.keys();
  expect(refused).not.toBe(first);
  expect(retried).toBe(first);
});

it('reuses the key for an immediate retry after a lost response', async () => {
  const view = mount();
  view.loseResponse();
  await view.rename('X');
  await view.rename('X');
  expect(view.send.mock.calls[1]).toEqual(view.send.mock.calls[0]);
});

it('keeps the earlier key after a receipt when attempts are independent', async () => {
  const view = mount(true);
  view.loseResponse();

  await view.rename('X');
  await view.rename('Y');
  expect(view.result.current.command.receipt).toEqual({ id: 'run-1' });
  await view.rename('X');
  const [first, accepted, retried] = view.keys();
  expect(accepted).not.toBe(first);
  expect(retried).toBe(first);
});

it.each([
  ['rate limiting', new APIError(429, 'Too Many Requests'), 1],
  ['contention', new APIError(409, 'Conflict', { detail: { code: 'command_busy' } }), 2],
] as const)('retains the key through %s even with a generic refusal', async (_, failure, reads) => {
  const view = mount();
  await waitFor(() => expect(view.result.current.name).toBe('Original'));
  view.loseResponse();
  await view.rename('X');
  view.send.mockRejectedValueOnce(failure);
  await view.rename('X');
  expect(view.result.current.command.uncertain).toBe(true);
  expect(view.read).toHaveBeenCalledTimes(reads);

  await view.rename('X');
  expect(new Set(view.keys()).size).toBe(1);
  expect(view.result.current.command.uncertain).toBe(false);
});
