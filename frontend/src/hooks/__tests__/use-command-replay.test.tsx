import { renderHook } from '@testing-library/react';
import { StrictMode } from 'react';
import { expect, it } from 'vitest';
import { commandSignature, useCommandReplay } from '../use-command-replay';

it('blocks another attempt until the active one finishes, even after reset', () => {
  const { result } = renderHook(() => useCommandReplay());
  expect(result.current.begin('first')).not.toBeNull();
  expect(result.current.begin('first')).toBeNull();
  result.current.reset();
  expect(result.current.begin('second')).toBeNull();
  result.current.finish();
  expect(result.current.begin('second')).not.toBeNull();
});

it('replays only the same operation, target, revision and body across renders', () => {
  const { result, rerender } = renderHook(() => useCommandReplay());
  const signature = commandSignature('update', ['target', 'revision', { title: 'Original' }]);
  const attempt = result.current.begin(signature)!;
  result.current.retain(attempt);
  result.current.finish();
  rerender();

  for (const other of [
    commandSignature('archive', ['target', 'revision', { title: 'Original' }]),
    commandSignature('update', ['other', 'revision', { title: 'Original' }]),
    commandSignature('update', ['target', 'new-revision', { title: 'Original' }]),
    commandSignature('update', ['target', 'revision', { title: 'Changed' }]),
  ]) {
    const different = result.current.begin(other)!;
    expect(different.key).not.toBe(attempt.key);
    expect(different.replay).toBe(false);
    result.current.confirm(different);
    result.current.finish();
  }

  const replay = result.current.begin(signature)!;
  expect(replay.key).toBe(attempt.key);
  expect(replay.replay).toBe(true);
  result.current.confirm(replay);
  result.current.finish();
  expect(result.current.begin(signature)?.key).not.toBe(attempt.key);
});

it('keeps an unresolved replay until confirmation or explicit reset', () => {
  const { result } = renderHook(() => useCommandReplay());
  const attempt = result.current.begin('command')!;
  result.current.retain(attempt);
  result.current.finish();
  expect(result.current.begin('command')?.key).toBe(attempt.key);
  result.current.finish();
  expect(result.current.begin('command')?.key).toBe(attempt.key);
  result.current.finish();
  result.current.reset();
  expect(result.current.begin('command')?.key).not.toBe(attempt.key);
});

it('tracks unmount after the StrictMode effect setup repeats', () => {
  const { result, unmount } = renderHook(() => useCommandReplay(), { wrapper: StrictMode });
  const replay = result.current;
  expect(replay.isMounted()).toBe(true);
  unmount();
  expect(replay.isMounted()).toBe(false);
});
