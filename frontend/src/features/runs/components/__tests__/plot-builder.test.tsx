import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, describe, expect, it, vi } from 'vitest';

vi.mock('next-themes', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }));

import { PlotBuilder } from '@/features/runs/components/plot-builder';
import type { PlotLayout } from '@/lib/validation/plot-layout.schema';
import type { RunDataVariable } from '@/lib/validation/runs.schema';

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom
// does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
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
  render(<PlotBuilder {...props} />);
  return props;
}

describe('PlotBuilder', () => {
  it("lists each axis with its unit and a swatch in the chart's colour", () => {
    // The swatch reads the same `--chart-*` token the curve does, so setting
    // slot 1 here is what the chart would be drawn with.
    document.documentElement.style.setProperty('--chart-1', 'rebeccapurple');
    try {
      renderBuilder();

      expect(screen.getByTestId('plot-axis-1')).toHaveTextContent('Y1%');
      expect(screen.getByTestId('plot-axis-2')).toHaveTextContent('Y2pH');
      // The chart colours by position in `variables`, and the axis line takes
      // the colour of the first variable on it.
      expect(screen.getByTestId('plot-axis-swatch-1')).toHaveStyle({
        backgroundColor: 'rebeccapurple',
      });
    } finally {
      document.documentElement.style.removeProperty('--chart-1');
    }
  });

  it('toggles a variable off the plot', async () => {
    const { onToggleVariable } = renderBuilder();

    await userEvent.click(screen.getByLabelText('pH display'));

    expect(onToggleVariable).toHaveBeenCalledWith('pH');
  });

  it('moves a variable to another axis', async () => {
    const { onSetAxis } = renderBuilder();

    await userEvent.click(screen.getByLabelText('Axis for DO display'));
    await userEvent.click(screen.getByRole('option', { name: 'Y2' }));

    expect(onSetAxis).toHaveBeenCalledWith('DO', 2);
  });

  // Only the drawn axes plus the next one: an axis nothing would open is not a
  // place a variable can go.
  it('offers one axis beyond the drawn ones', async () => {
    renderBuilder();

    await userEvent.click(screen.getByLabelText('Axis for DO display'));

    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Y1',
      'Y2',
      'Y3',
    ]);
  });

  // Four is the engine's cap, so there is no fifth to offer.
  it('offers no axis past the fourth', async () => {
    renderBuilder({
      layout: {
        axes: [1, 2, 3, 4].map((id) => ({
          id: id as 1 | 2 | 3 | 4,
          unit: '%',
          variables: [`V${id}`],
        })),
        hidden: [],
      },
      variables: [1, 2, 3, 4].map((id) => variable(`V${id}`, '%')),
    });

    await userEvent.click(screen.getByLabelText('Axis for V1 display'));

    expect(screen.getAllByRole('option').map((option) => option.textContent)).toEqual([
      'Y1',
      'Y2',
      'Y3',
      'Y4',
    ]);
  });

  it('counts the hidden variables and drops their axis select', () => {
    renderBuilder({ layout: { ...LAYOUT, hidden: ['pH'] } });

    expect(screen.getByText('1 hidden')).toBeInTheDocument();
    expect(screen.getByLabelText('pH display')).not.toBeChecked();
    expect(screen.queryByLabelText('Axis for pH display')).toBeNull();
  });

  it('warns when an axis holds more than one unit', () => {
    renderBuilder({
      layout: {
        axes: [{ id: 1, unit: '%', variables: ['DO', 'pH'], mixed: true }],
        hidden: [],
      },
    });

    expect(screen.getByTestId('plot-axis-1')).toHaveTextContent('mixed units');
  });

  it('leaves no mixed-units warning on single-unit axes', () => {
    renderBuilder();

    expect(screen.queryByText('mixed units')).toBeNull();
  });

  it('has nothing to reset while the layout is the auto one', () => {
    renderBuilder({ isCustom: false });

    expect(screen.getByRole('button', { name: 'Reset to auto' })).toBeDisabled();
  });

  it('resets a custom layout', async () => {
    const { onReset } = renderBuilder({ isCustom: true });

    await userEvent.click(screen.getByRole('button', { name: 'Reset to auto' }));

    expect(onReset).toHaveBeenCalled();
  });

  it('renders nothing for a run with no variables', () => {
    const { container } = render(
      <PlotBuilder
        variables={[]}
        layout={{ axes: [], hidden: [] }}
        onToggleVariable={vi.fn()}
        onSetAxis={vi.fn()}
        onReset={vi.fn()}
        isCustom={false}
      />
    );

    expect(container).toBeEmptyDOMElement();
  });
});
