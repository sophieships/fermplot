import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

import { PlotBuilder } from '@/features/runs/components/plot-builder';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom does
// not implement, and scrolls the chosen option into view.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

// `useIsMobile` decides on `window.innerWidth` (it also registers a `matchMedia`
// listener, which the shared setup stubs); 390 is the iPhone width #478 is about.
beforeEach(() => {
  vi.stubGlobal('innerWidth', 390);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function variable(name: string, unit: string | null): RunDataVariable {
  return {
    variable_name: name,
    variable_display_name: `${name} display`,
    unit,
    times: [0],
    values: [1],
  };
}

const VARIABLES = [variable('DO', '%'), variable('pH', 'pH')];

const LAYOUT: PlotLayout = {
  axes: [
    { id: 1, unit: '%', variables: ['DO'] },
    { id: 2, unit: 'pH', variables: ['pH'] },
  ],
  hidden: [],
};

function renderBuilder(overrides: Partial<React.ComponentProps<typeof PlotBuilder>> = {}) {
  const props = {
    variables: VARIABLES,
    layout: LAYOUT,
    onToggleVariable: vi.fn(),
    onSetAxis: vi.fn(),
    onReset: vi.fn(),
    isCustom: false,
    ...overrides,
  };
  const { container } = render(<PlotBuilder {...props} />);
  return { ...props, container };
}

describe('PlotBuilder on a phone', () => {
  it('collapses to a button and a one-line summary', () => {
    renderBuilder();

    expect(screen.getByTestId('plot-builder-sheet-trigger')).toBeInTheDocument();
    expect(screen.getByTestId('plot-builder-summary')).toHaveTextContent('2 shown · 2 axes');
    // The chips are what will not fit the column, so they must not be in it.
    expect(screen.queryByTestId('plot-axis-1')).not.toBeInTheDocument();
    expect(screen.queryByTestId('plot-variable-DO')).not.toBeInTheDocument();
  });

  it('counts what the chart draws, not what the layout stores', () => {
    // Hiding pH empties its axis, so the chart draws one.
    renderBuilder({ layout: { ...LAYOUT, hidden: ['pH'] } });

    expect(screen.getByTestId('plot-builder-summary')).toHaveTextContent('1 shown · 1 axis');
  });

  it('opens the same controls in a sheet', async () => {
    renderBuilder();

    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    const sheet = await screen.findByRole('dialog');
    expect(sheet).toContainElement(screen.getByTestId('plot-axis-1'));
    expect(sheet).toContainElement(screen.getByTestId('plot-axis-2'));
    expect(screen.getByTestId('plot-axis-1')).toHaveTextContent('Y1%');
  });

  it('toggles a variable off the plot from the sheet', async () => {
    const props = renderBuilder();
    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    await userEvent.click(await screen.findByLabelText('DO display'));

    expect(props.onToggleVariable).toHaveBeenCalledWith('DO');
  });

  it('moves a variable to another axis from the sheet', async () => {
    const props = renderBuilder();
    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    await userEvent.click(await screen.findByLabelText('Axis for DO display'));
    await userEvent.click(screen.getByRole('option', { name: 'Y2' }));

    expect(props.onSetAxis).toHaveBeenCalledWith('DO', 2);
  });

  // Radix portals `SelectContent` outside the sheet's subtree, so every click on
  // an axis option is a candidate `onPointerDownOutside` for the dialog. A sheet
  // that closed on the first edit would still pass the callback assertions above.
  it('stays open through an axis change', async () => {
    renderBuilder();
    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    await userEvent.click(await screen.findByLabelText('Axis for DO display'));
    await userEvent.click(screen.getByRole('option', { name: 'Y2' }));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByTestId('plot-axis-1')).toBeInTheDocument();
  });

  it('stays open through a visibility toggle', async () => {
    renderBuilder();
    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    await userEvent.click(await screen.findByLabelText('DO display'));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('resets a custom layout from the sheet', async () => {
    const props = renderBuilder({ isCustom: true });
    await userEvent.click(screen.getByTestId('plot-builder-sheet-trigger'));

    await userEvent.click(await screen.findByRole('button', { name: 'Reset to auto' }));

    expect(props.onReset).toHaveBeenCalledTimes(1);
  });

  // Not even the border and the summary line: a run with no variables has nothing
  // to say about its plot on a phone either.
  it('renders nothing for a run with no variables', () => {
    const { container } = renderBuilder({ variables: [], layout: { axes: [], hidden: [] } });

    expect(container).toBeEmptyDOMElement();
  });
});
