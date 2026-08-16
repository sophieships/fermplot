import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ workspaceId: 'ws-1' as string | null }));

vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({
    principal: mocks.workspaceId ? { active_workspace: { id: mocks.workspaceId } } : null,
  }),
}));

import { usePlotLayout } from '@/features/runs/hooks/use-plot-layout';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

function variable(name: string, unit: string | null): RunDataVariable {
  return {
    variable_name: name,
    variable_display_name: `${name} display`,
    unit,
    times: [0, 1],
    values: [1, 2],
  };
}

const VARIABLES: RunDataVariable[] = [
  variable('DO', '%'),
  variable('pH', 'pH'),
  variable('CO2', '%'),
];

// The shared setup swaps `localStorage` for bare mock functions, so a test that
// wants persistence has to give them somewhere to persist to.
const store = new Map<string, string>();

function keyFor(workspaceId: string, runId: string): string {
  return `fermplot.plot-layout.v1.${workspaceId}.${runId}`;
}

beforeEach(() => {
  mocks.workspaceId = 'ws-1';
  store.clear();
  vi.mocked(localStorage.getItem).mockImplementation((key: string) => store.get(key) ?? null);
  vi.mocked(localStorage.setItem).mockImplementation((key: string, value: string) => {
    store.set(key, value);
  });
  vi.mocked(localStorage.removeItem).mockImplementation((key: string) => {
    store.delete(key);
  });
});

describe('usePlotLayout', () => {
  it('starts from the auto layout when nothing is stored', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    expect(result.current.isCustom).toBe(false);
    expect(result.current.layout.axes.map((axis) => axis.variables)).toEqual([
      ['DO', 'CO2'],
      ['pH'],
    ]);
    expect(result.current.layout.hidden).toEqual([]);
  });

  it('persists a hidden variable under the workspace-scoped key and restores it', () => {
    const { result, unmount } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.toggleVariable('pH'));

    expect(result.current.layout.hidden).toEqual(['pH']);
    expect([...store.keys()]).toEqual([keyFor('ws-1', 'run-1')]);

    unmount();
    const restored = renderHook(() => usePlotLayout('run-1', VARIABLES));

    expect(restored.result.current.layout.hidden).toEqual(['pH']);
    expect(restored.result.current.isCustom).toBe(true);
  });

  it('leaves another run on the auto layout', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));
    act(() => result.current.toggleVariable('pH'));

    const other = renderHook(() => usePlotLayout('run-2', VARIABLES));

    expect(other.result.current.layout.hidden).toEqual([]);
    expect(other.result.current.isCustom).toBe(false);
  });

  it("does not read another workspace's layout for the same run", () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));
    act(() => result.current.toggleVariable('pH'));

    mocks.workspaceId = 'ws-2';
    const other = renderHook(() => usePlotLayout('run-1', VARIABLES));

    expect(other.result.current.layout.hidden).toEqual([]);
  });

  it('neither reads nor writes before a workspace is active', () => {
    mocks.workspaceId = null;
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.toggleVariable('pH'));

    expect(result.current.layout.hidden).toEqual(['pH']);
    expect(store.size).toBe(0);
  });

  it('falls back to the auto layout when the stored entry is not JSON', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    store.set(keyFor('ws-1', 'run-1'), '{not json');

    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    expect(result.current.isCustom).toBe(false);
    expect(result.current.layout.axes.map((axis) => axis.unit)).toEqual(['%', 'pH']);
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it('falls back to the auto layout when the stored entry fails the schema', () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    store.set(keyFor('ws-1', 'run-1'), JSON.stringify({ axes: [{ id: 9 }], hidden: 'none' }));

    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    expect(result.current.isCustom).toBe(false);
    expect(consoleError).toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it('drops variables the run no longer delivers and places new ones by unit', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));
    act(() => result.current.setAxis('CO2', 2));

    const next = [variable('DO', '%'), variable('pH', 'pH'), variable('TEMP', '°C')];
    const restored = renderHook(() => usePlotLayout('run-1', next));

    expect(restored.result.current.layout.axes.map((axis) => axis.variables)).toEqual([
      ['DO'],
      ['pH'],
      ['TEMP'],
    ]);
  });

  it('prunes a hidden variable the run no longer delivers', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));
    act(() => result.current.toggleVariable('pH'));

    const restored = renderHook(() => usePlotLayout('run-1', [variable('DO', '%')]));

    expect(restored.result.current.layout.hidden).toEqual([]);
  });

  it('moves a variable to another axis and flags the mixed units', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.setAxis('DO', 2));

    expect(result.current.layout.axes).toEqual([
      { id: 1, unit: '%', variables: ['CO2'] },
      { id: 2, unit: 'pH', variables: ['pH', 'DO'], mixed: true },
    ]);
  });

  it('renumbers the axes when a move empties one', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.setAxis('pH', 1));

    expect(result.current.layout.axes).toEqual([
      { id: 1, unit: '%', variables: ['DO', 'CO2', 'pH'], mixed: true },
    ]);
  });

  it('opens a new axis for a variable moved past the drawn ones', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.setAxis('CO2', 3));

    expect(result.current.layout.axes.map((axis) => axis.variables)).toEqual([
      ['DO'],
      ['pH'],
      ['CO2'],
    ]);
  });

  it('takes a variable off the plot when it is moved to no axis', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));

    act(() => result.current.setAxis('pH', null));

    expect(result.current.layout.hidden).toEqual(['pH']);
    expect(result.current.layout.axes.map((axis) => axis.variables)).toEqual([
      ['DO', 'CO2'],
      ['pH'],
    ]);
  });

  it('returns to the auto layout and forgets the stored entry on reset', () => {
    const { result } = renderHook(() => usePlotLayout('run-1', VARIABLES));
    act(() => result.current.setAxis('DO', 2));

    act(() => result.current.resetToAuto());

    expect(result.current.isCustom).toBe(false);
    expect(result.current.layout.axes.map((axis) => axis.variables)).toEqual([
      ['DO', 'CO2'],
      ['pH'],
    ]);
    expect(store.size).toBe(0);
  });

  it('keeps the layout across a data reload that hands back new variable objects', () => {
    const { result, rerender } = renderHook(({ vars }) => usePlotLayout('run-1', vars), {
      initialProps: { vars: VARIABLES },
    });
    act(() => result.current.toggleVariable('pH'));

    rerender({ vars: VARIABLES.map((entry) => ({ ...entry })) });

    expect(result.current.layout.hidden).toEqual(['pH']);
  });
});
