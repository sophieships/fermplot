import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CohortMobileSheet } from '../components/cohort-mobile-sheet';
import { CohortStrip } from '../components/cohort-strip';
import { useRunHighlight } from '../hooks/use-run-highlight';

const RUNS = [
  { id: 'run-a', name: 'U08', slot: 0, dash: 0, condition: null },
  { id: 'run-b', name: 'DOE08-U28', slot: 0, dash: 1, condition: null },
];

function renderStrip(overrides: Partial<Parameters<typeof CohortStrip>[0]> = {}) {
  const props = {
    runs: RUNS,
    cap: 12,
    viewMode: 'grid' as const,
    slotColor: () => 'rgb(0, 0, 0)',
    highlightRunId: null,
    pinnedRunId: null,
    onHover: vi.fn(),
    onFocus: vi.fn(),
    onTogglePin: vi.fn(),
    onRemove: vi.fn(),
    onAddRuns: vi.fn(),
    ...overrides,
  };
  render(<CohortStrip {...props} />);
  return props;
}

describe('CohortStrip highlight', () => {
  it('reports hover and focus of a chip separately and pins it on click', async () => {
    const user = userEvent.setup();
    const props = renderStrip();
    const chip = screen.getByRole('button', { name: 'Highlight DOE08-U28 in every chart' });

    fireEvent.mouseEnter(chip);
    expect(props.onHover).toHaveBeenLastCalledWith('run-b');
    fireEvent.mouseLeave(chip);
    expect(props.onHover).toHaveBeenLastCalledWith(null);
    expect(props.onFocus).not.toHaveBeenCalled();

    fireEvent.focus(chip);
    expect(props.onFocus).toHaveBeenLastCalledWith('run-b');
    fireEvent.blur(chip);
    expect(props.onFocus).toHaveBeenLastCalledWith(null);

    await user.click(chip);
    expect(props.onTogglePin).toHaveBeenCalledWith('run-b');
    expect(props.onFocus).toHaveBeenLastCalledWith(null);
  });

  it('keeps the keyboard focus highlight when a chip is pinned with Enter', async () => {
    const user = userEvent.setup();
    const props = renderStrip();

    await user.tab();
    await user.keyboard('{Enter}');

    expect(props.onTogglePin).toHaveBeenCalledWith('run-a');
    expect(props.onFocus).toHaveBeenLastCalledWith('run-a');
  });

  it('marks the highlighted chip and reports the pinned one as pressed', () => {
    renderStrip({ highlightRunId: 'run-a', pinnedRunId: 'run-a' });

    expect(
      screen.getAllByTestId('cohort-chip').map((chip) => chip.dataset.highlighted ?? null)
    ).toEqual(['true', null]);
    expect(screen.getByRole('button', { name: 'Highlight U08 in every chart' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
  });

  it('dashes a run that shares a color with an earlier one in Grid', () => {
    renderStrip({ viewMode: 'grid' });

    const dashes = screen
      .getAllByTestId('cohort-chip')
      .map((chip) => chip.querySelector('line')?.getAttribute('stroke-dasharray') ?? null);
    expect(dashes).toEqual([null, '6 3']);
  });

  it('draws solid samples at the run line widths in Overlay', () => {
    renderStrip({ viewMode: 'overlay' });

    const samples = screen.getAllByTestId('cohort-chip').map((chip) => chip.querySelector('line'));
    expect(samples.map((line) => line?.getAttribute('stroke-dasharray'))).toEqual([null, null]);
    expect(samples.map((line) => line?.getAttribute('stroke-width'))).toEqual(['1.5', '2.5']);
  });
});

describe('CohortMobileSheet highlight', () => {
  it('pins a run from its row and marks the pinned row as pressed', async () => {
    const user = userEvent.setup();
    const onTogglePin = vi.fn();
    render(
      <CohortMobileSheet
        runs={RUNS.map((run) => ({ ...run, failed: false }))}
        cap={12}
        slotColor={() => 'rgb(0, 0, 0)'}
        open={true}
        onOpenChange={vi.fn()}
        pinnedRunId="run-a"
        onTogglePin={onTogglePin}
        onRemove={vi.fn()}
        onAddRuns={vi.fn()}
      />
    );

    expect(screen.getByRole('button', { name: 'Highlight U08 in every chart' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    await user.click(screen.getByRole('button', { name: 'Highlight DOE08-U28 in every chart' }));
    expect(onTogglePin).toHaveBeenCalledWith('run-b');
  });
});

describe('useRunHighlight', () => {
  it('shows the hovered run over the pinned one and falls back to the pin', () => {
    const { result } = renderHook(() => useRunHighlight(['run-a', 'run-b']));

    act(() => result.current.togglePin('run-a'));
    act(() => result.current.hover('run-b'));
    expect(result.current.runId).toBe('run-b');

    act(() => result.current.hover(null));
    expect(result.current.runId).toBe('run-a');

    act(() => result.current.togglePin('run-a'));
    expect(result.current.runId).toBeNull();
  });

  it('keeps the focused chip highlighted after the pointer leaves it', () => {
    const { result } = renderHook(() => useRunHighlight(['run-a', 'run-b']));

    act(() => result.current.focus('run-a'));
    act(() => result.current.hover('run-a'));
    act(() => result.current.hover(null));
    expect(result.current.runId).toBe('run-a');

    act(() => result.current.focus(null));
    expect(result.current.runId).toBeNull();
  });

  it('does not restore the pin when a removed run is added back', () => {
    const ids = { both: ['run-a', 'run-b'], one: ['run-a'] };
    const { result, rerender } = renderHook(({ ids }) => useRunHighlight(ids), {
      initialProps: { ids: ids.both },
    });

    act(() => result.current.togglePin('run-b'));
    rerender({ ids: ids.one });
    rerender({ ids: ids.both });

    expect(result.current.runId).toBeNull();
    expect(result.current.pinnedRunId).toBeNull();
  });

  it('drops the pin when the pinned run leaves the cohort', () => {
    const { result, rerender } = renderHook(({ ids }) => useRunHighlight(ids), {
      initialProps: { ids: ['run-a', 'run-b'] },
    });

    act(() => result.current.togglePin('run-b'));
    rerender({ ids: ['run-a'] });

    expect(result.current.runId).toBeNull();
    expect(result.current.pinnedRunId).toBeNull();
  });
});
