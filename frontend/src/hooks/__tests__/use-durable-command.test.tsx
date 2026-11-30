import { act, renderHook, waitFor } from '@testing-library/react';
import { StrictMode } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { z } from 'zod';
import { createTestQueryClient, testQueryWrapper } from '@/__tests__/query-client';
import { blockSessionStorage, sessionStore } from '@/__tests__/session-storage';
import { APIError, isAPIError, NetworkError } from '@/lib/api/errors';
import { removeSignedInStorage, signedInStorageKey } from '@/lib/storage';
import { useDurableCommand } from '../use-durable-command';

const user = vi.hoisted(() => ({ scopeKey: 'alice:ws-1' }));
vi.mock('@/providers/auth-provider', () => ({ useCurrentUser: () => user }));

type Body = { name: string };
const send = vi.fn<(body: Body, key: string) => Promise<{ id: string }>>();
const refusal = (failure: unknown) =>
  isAPIError(failure) && failure.status < 500 ? { error: 'Refused.' } : null;
let store: Map<string, string>;

function mount(
  target = 'target-1',
  { client = createTestQueryClient(), invalidate = [['things']] } = {}
) {
  const Query = testQueryWrapper(client);
  return renderHook(
    (props: { target: string }) =>
      useDurableCommand({
        operation: 'things.make',
        target: props.target,
        input: z.object({ name: z.string() }),
        send,
        refusal,
        invalidate,
      }),
    {
      initialProps: { target },
      wrapper: ({ children }) => (
        <StrictMode>
          <Query>{children}</Query>
        </StrictMode>
      ),
    }
  );
}

function later() {
  let answer!: { resolve: (receipt: { id: string }) => void; reject: (failure: unknown) => void };
  const promise = new Promise<{ id: string }>((resolve, reject) => {
    answer = { resolve, reject };
  });
  send.mockReturnValueOnce(promise);
  return answer;
}

function sendA(view: ReturnType<typeof mount>) {
  act(() => void view.result.current.run({ name: 'A' }));
}

function slowRefresh(client: ReturnType<typeof createTestQueryClient>) {
  const refresh = { done: () => {} };
  vi.spyOn(client, 'invalidateQueries').mockReturnValueOnce(
    new Promise<void>((resolve) => {
      refresh.done = resolve;
    })
  );
  return refresh;
}

async function settle() {
  await act(async () => {});
}

beforeEach(() => {
  vi.clearAllMocks();
  send.mockReset();
  user.scopeKey = 'alice:ws-1';
  store = sessionStore();
  removeSignedInStorage();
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

it.each([
  ['a receipt', (answer: ReturnType<typeof later>) => answer.resolve({ id: 'a' })],
  ['a refusal', (answer: ReturnType<typeof later>) => answer.reject(new APIError(422, 'No', {}))],
])('keeps a newer command’s key when an earlier one gets %s late', async (_, settleLate) => {
  const late = later();
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  const first = mount();
  sendA(first);
  first.unmount();
  const second = mount();
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  await settle();
  await act(() => second.result.current.run({ name: 'B' }));
  await act(async () => settleLate(late));
  second.unmount();

  send.mockResolvedValueOnce({ id: 'made' });
  mount();
  await waitFor(() => expect(send).toHaveBeenCalledTimes(4));
  expect(send.mock.calls[3]).toEqual(send.mock.calls[2]);
});

it('never sends a command again after a late failure follows its receipt', async () => {
  const late = later();
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  sendA(first);
  first.unmount();
  const second = mount();
  await waitFor(() => expect(second.result.current.receipt).toEqual({ id: 'made' }));
  await act(async () => late.reject(new NetworkError('Response lost')));
  second.unmount();

  mount();
  await settle();
  expect(send).toHaveBeenCalledTimes(2);
  expect(store.size).toBe(0);
});

it('stores nothing again when a failure arrives after the tab was cleared at sign-out', async () => {
  const late = later();
  const first = mount();
  sendA(first);
  first.unmount();
  store.clear();

  await act(async () => late.reject(new NetworkError('Response lost')));
  expect(store.size).toBe(0);
});

it('shows on the next mount a receipt that arrived after the page left', async () => {
  const late = later();
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  sendA(first);
  first.unmount();
  await act(async () => late.resolve({ id: 'made' }));

  const second = mount();
  await waitFor(() => expect(second.result.current.receipt).toEqual({ id: 'made' }));
  expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
});

it('sends a held command once the running one settles when the target changes meanwhile', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  const before = mount('target-2');
  await act(() => before.result.current.run({ name: 'B' }));
  before.unmount();

  const running = later();
  send.mockResolvedValueOnce({ id: 'made' });
  const view = mount('target-1');
  sendA(view);
  view.rerender({ target: 'target-2' });
  await settle();
  expect(send).toHaveBeenCalledTimes(2);

  await act(async () => running.resolve({ id: 'a' }));
  await waitFor(() => expect(send).toHaveBeenCalledTimes(3));
  expect(send.mock.calls[2]).toEqual(send.mock.calls[0]);
});

it('sends a held command at most once while a mount moves between targets', async () => {
  send.mockRejectedValue(new NetworkError('Response lost'));
  const first = mount('target-1');
  await act(() => first.result.current.run({ name: 'A' }));
  first.unmount();

  const view = mount('target-1');
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  await settle();
  view.rerender({ target: 'target-2' });
  await settle();
  view.rerender({ target: 'target-1' });
  await settle();
  expect(send).toHaveBeenCalledTimes(2);
});

it.each([
  ['unparseable text', '{not json'],
  ['an entry with no signature', '{"key":"k"}'],
])('drops %s held for a target and sends nothing', async (_, stored) => {
  store.set(signedInStorageKey('alice:ws-1', 'command.things.make.target-1'), stored);

  mount();
  await settle();
  expect(send).not.toHaveBeenCalled();
  expect(store.size).toBe(0);
});

it('keeps a lost command for the next mount on the page while session storage is unavailable', async () => {
  blockSessionStorage();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  send.mockResolvedValueOnce({ id: 'made' });
  const first = mount();
  await act(() => first.result.current.run({ name: 'A' }));
  first.unmount();

  const second = mount();
  await waitFor(() => expect(second.result.current.receipt).toEqual({ id: 'made' }));
  expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
});

it('sends a command again on the next mount when every answer to it arrived after its page left', async () => {
  const original = later();
  const replayed = later();
  const first = mount();
  sendA(first);
  first.unmount();
  const second = mount();
  await waitFor(() => expect(send).toHaveBeenCalledTimes(2));
  await act(async () => original.reject(new APIError(422, 'Unprocessable', {})));
  second.unmount();
  await act(async () => replayed.resolve({ id: 'made' }));

  send.mockResolvedValueOnce({ id: 'made' });
  const third = mount();
  await waitFor(() => expect(third.result.current.receipt).toEqual({ id: 'made' }));
  expect(send.mock.calls[2]).toEqual(send.mock.calls[0]);
});

it('sends a held command for the new target once the answered one has refreshed its queries', async () => {
  send.mockRejectedValueOnce(new NetworkError('Response lost'));
  const before = mount('target-2');
  await act(() => before.result.current.run({ name: 'B' }));
  before.unmount();

  const client = createTestQueryClient();
  const refresh = slowRefresh(client);
  const running = later();
  send.mockResolvedValueOnce({ id: 'made' });
  const view = mount('target-1', { client });
  sendA(view);
  view.rerender({ target: 'target-2' });
  await act(async () => running.resolve({ id: 'a' }));
  await settle();
  expect(send).toHaveBeenCalledTimes(2);

  await act(async () => refresh.done());
  await waitFor(() => expect(send).toHaveBeenCalledTimes(3));
  expect(send.mock.calls[2]).toEqual(send.mock.calls[0]);
});

it('stays busy and sends nothing more until an answered command has refreshed its queries', async () => {
  const client = createTestQueryClient();
  const refresh = slowRefresh(client);
  send.mockResolvedValue({ id: 'made' });
  const view = mount('target-1', { client });
  sendA(view);
  await waitFor(() => expect(view.result.current.receipt).toEqual({ id: 'made' }));
  expect(view.result.current.busy).toBe(true);
  sendA(view);
  await settle();
  expect(send).toHaveBeenCalledTimes(1);

  await act(async () => refresh.done());
  expect(view.result.current.busy).toBe(false);
});
