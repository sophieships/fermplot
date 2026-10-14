import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CohortStrip } from '../components/cohort-strip';
import { useRunHighlight } from '../hooks/use-run-highlight';

const RUNS = [
  { id: 'run-a', name: 'U08', slot: 0 },
  { id: 'run-b', name: 'DOE08-U28', slot: 8 },
];

function renderStrip(overrides: Partial<Parameters<typeof CohortStrip>[0]> = {}) {
  const props = {
    runs: RUNS,
    cap: 12,
    slotColor: () => 'rgb(0, 0, 0)',
    highlightRunId: null,
    pinnedRunId: null,
    onPreview: vi.fn(),
    onTogglePin: vi.fn(),
    onRemove: vi.fn(),
    onAddRuns: vi.fn(),
    ...overrides,
  };
  render(<CohortStrip {...props} />);
  return props;
}

describe('CohortStrip highlight', () => {
  it('previews a run while its chip is hovered and pins it on click', async () => {
    const user = userEvent.setup();
    const props = renderStrip();
    const chip = screen.getByRole('button', { name: 'Highlight DOE08-U28 in every chart' });

    fireEvent.mouseEnter(chip);
    expect(props.onPreview).toHaveBeenLastCalledWith('run-b');
    fireEvent.mouseLeave(chip);
    expect(props.onPreview).toHaveBeenLastCalledWith(null);

    await user.click(chip);
    expect(props.onTogglePin).toHaveBeenCalledWith('run-b');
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

  it('draws a run reusing a colour with a line twice as wide as the others', () => {
    renderStrip();

    const widths = screen
      .getAllByTestId('cohort-chip')
      .map((chip) => chip.querySelector('line')?.getAttribute('stroke-width'));
    expect(widths).toEqual(['1.5', '3']);
  });
});

describe('useRunHighlight', () => {
  it('shows the previewed run over the pinned one and falls back to the pin', () => {
    const { result } = renderHook(() => useRunHighlight(['run-a', 'run-b']));

    act(() => result.current.togglePin('run-a'));
    act(() => result.current.preview('run-b'));
    expect(result.current.runId).toBe('run-b');

    act(() => result.current.preview(null));
    expect(result.current.runId).toBe('run-a');

    act(() => result.current.togglePin('run-a'));
    expect(result.current.runId).toBeNull();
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
