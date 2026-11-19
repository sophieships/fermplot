import { act, renderHook, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { testQueryWrapper } from '@/__tests__/query-client';
import { blockSessionStorage, sessionStore } from '@/__tests__/session-storage';
import { APIError, isAPIError, NetworkError } from '@/lib/api/errors';
import { useDurableCommand } from '../use-durable-command';

const user = vi.hoisted(() => ({ scopeKey: 'alice:ws-1' }));
vi.mock('@/providers/auth-provider', () => ({ useCurrentUser: () => user }));

type Body = { name: string };
const send = vi.fn<(body: Body, key: string) => Promise<{ id: string }>>();
const refusal = (failure: unknown) =>
  isAPIError(failure) && failure.status < 500 ? { error: 'Refused.' } : null;
let store: Map<string, string>;

function mount(target = 'target-1') {
  const Query = testQueryWrapper();
  return renderHook(
    () =>
      useDurableCommand({
        operation: 'things.make',
        target,
        input: z.object({ name: z.string() }),
        send,
        refusal,
      }),
    {
      wrapper: ({ children }) => (
        <StrictMode>
          <Query>{children}</Query>
        </StrictMode>
      ),
    }
  );
}

async function settle() {
  await act(async () => {});
}

beforeEach(() => {
  vi.clearAllMocks();
  send.mockReset();
  user.scopeKey = 'alice:ws-1';
  store = sessionStore();
});

it('sends a lost command once more on the next mount, under its key, and keeps the receipt', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  expect(first.result.current.error).toMatch(/could not be confirmed/);
  first.unmount();

  const second = mount();
  await waitFor(() => expect(second.result.current.receipt).toEqual({ id: 'made' }));
  expect(send).toHaveBeenCalledTimes(2);
  expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
  second.unmount();

  mount();
  await settle();
  expect(send).toHaveBeenCalledTimes(2);
});

it('sends a command again on the next mount when the page left before any answer', async () => {
  send.mockReturnValueOnce(new Promise(() => {}));
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  act(() => void first.result.current.run({ name: 'A' }));
  first.unmount();

  const second = mount();
  await waitFor(() => expect(second.result.current.receipt).toEqual({ id: 'made' }));
  expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
});

it.each([
  ['a receipt', () => send.mockResolvedValueOnce({ id: 'made' })],
  ['a refusal', () => send.mockRejectedValueOnce(new APIError(422, 'Unprocessable', {}))],
])('sends nothing on the next mount after %s', async (_, answer) => {
  answer();
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  first.unmount();

  mount();
  await settle();
  expect(send).toHaveBeenCalledTimes(1);
  expect(store.size).toBe(0);
});

it('never sends a lost command again after another was sent in its place', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  await act(() => first.result.current.run({ name: 'B' }));
  first.unmount();

  mount();
  await settle();
  expect(send.mock.calls.map(([body]) => body.name)).toEqual(['A', 'B']);
  expect(store.size).toBe(0);
});

it('gives two inputs, or two targets, different keys', async () => {
  send.mockRejectedValue(new NetworkError('Response lost'));
  const view = mount('target-1');
  await act(() => view.result.current.run({ name: 'A' }));
  await act(() => view.result.current.run({ name: 'B' }));
  await act(() => view.result.current.run({ name: 'B' }));
  const other = mount('target-2');
  await act(() => other.result.current.run({ name: 'A' }));

  const [a, b, bAgain, elsewhere] = send.mock.calls.map(([, key]) => key);
  expect(new Set([a, b, elsewhere]).size).toBe(3);
  expect(bAgain).toBe(b);
});

it('never repeats another sign-in or workspace’s command', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  first.unmount();

  user.scopeKey = 'bob:ws-2';
  mount().unmount();
  await settle();
  expect(send).toHaveBeenCalledTimes(1);

  send.mockResolvedValueOnce({ id: 'made' });
  user.scopeKey = 'alice:ws-1';
  mount();
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
});

it('drops a held command it cannot read and sends nothing', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  first.unmount();
  for (const key of store.keys()) {
    store.set(key, JSON.stringify({ signature: '["things.make",["target-1",{}]]', key: 'k' }));
  }

  mount();
  await settle();
  expect(send).toHaveBeenCalledTimes(1);
  expect(store.size).toBe(0);
});

it('still retries under the same key while session storage is unavailable', async () => {
  blockSessionStorage();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  send.mockResolvedValueOnce({ id: 'made' });
  const view = mount();
  await act(() => view.result.current.run({ name: 'A' }));
  await act(() => view.result.current.run({ name: 'A' }));

  expect(view.result.current.receipt).toEqual({ id: 'made' });
  expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
});
