import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { RunStatus } from '@/lib/run-status';
import { EMPTY_RUN_FILTERS, type RunsFilterState } from '@/lib/run-types';
import { FilterChipBar } from '../filter-chip-bar';
import { SelectionToolbar } from '../selection-toolbar';

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom
// does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

describe('SelectionToolbar at phone width', () => {
  function renderToolbar(selectedCount = 2) {
    render(
      <SelectionToolbar
        selectedCount={selectedCount}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={vi.fn()}
        onArchive={vi.fn()}
      />
    );
  }

  it('wraps its rows instead of overflowing them', () => {
    renderToolbar(3);

    const bar = screen.getByTestId('runs-selection-toolbar');
    expect(bar).toHaveClass('flex-wrap', 'max-w-full', 'min-h-[46px]');
    expect(bar.className).not.toMatch(/(?:^|\s)h-\[46px\]/);
  });

  it('states the compare cap inside the count', () => {
    renderToolbar(3);

    const bar = screen.getByTestId('runs-selection-toolbar');
    expect(bar).toHaveTextContent('3 of 12 selected');
  });

  // `aria-label` asserted directly: happy-dom applies no CSS, so the `hidden sm:inline` half
  // of a label still reaches the accessible-name computation.
  it.each(['Export CSV', 'Archive'])(
    'keeps %s named while its label goes quiet below sm',
    (name) => {
      renderToolbar();

      const button = screen.getByRole('button', { name });
      expect(button).toHaveAttribute('aria-label', name);
      expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
    }
  );

  it('leaves Export CSV showing its format below sm', () => {
    renderToolbar();

    const button = screen.getByRole('button', { name: 'Export CSV' });
    const hidden = [...button.querySelectorAll('.hidden')].map((node) => node.textContent).join('');
    expect(button.textContent).toContain('CSV');
    expect(hidden).not.toContain('CSV');
  });

  it('is one toolbar with a name', () => {
    renderToolbar();

    expect(screen.getByRole('toolbar', { name: 'Selection actions' })).toBeInTheDocument();
  });
});

describe('FilterChipBar at phone width', () => {
  function renderChips(overrides: Partial<RunsFilterState> = {}) {
    render(
      <FilterChipBar
        filters={{ ...EMPTY_RUN_FILTERS, ...overrides }}
        onFiltersChange={vi.fn()}
        onClearAll={vi.fn()}
      />
    );
  }

  it('wraps the chips and the add button', () => {
    renderChips({ status: [RunStatus.RUNNING] });

    expect(screen.getByTestId('runs-filter-chips')).toHaveClass('flex-wrap');
  });

  it('spells a status filter as attribute, operator and value', () => {
    renderChips({ status: [RunStatus.COMPLETED] });

    const chip = screen.getByTestId('filter-chip-status');
    expect(chip).toHaveTextContent('Status');
    expect(chip).toHaveTextContent('is');
    expect(chip).toHaveTextContent('Completed');
    expect(screen.queryByText('completed')).not.toBeInTheDocument();
  });

  it('says "is any of" once a status filter holds more than one status', () => {
    renderChips({ status: [RunStatus.COMPLETED, RunStatus.ARCHIVED] });

    const chip = screen.getByTestId('filter-chip-status');
    expect(chip).toHaveTextContent('is any of');
    expect(chip).toHaveTextContent('Completed, Archived');
  });

  it('offers only the statuses the backend writes', async () => {
    renderChips();
    const user = userEvent.setup();

    await user.click(screen.getByRole('button', { name: 'Filter' }));
    await user.click(screen.getByRole('option', { name: 'Status' }));
    await user.click(screen.getByRole('option', { name: 'Status is…' }));

    const options = within(screen.getByRole('listbox')).getAllByRole('option');
    expect(options.map((option) => option.textContent)).toEqual([
      'Draft',
      'Running',
      'Completed',
      'Archived',
    ]);
  });

  it('names what each remove button removes', () => {
    renderChips({ site: 'Basel pilot' });

    expect(
      screen.getByRole('button', { name: 'Remove filter: site is Basel pilot' })
    ).toBeInTheDocument();
  });

  it('offers Clear all only once something is filtered', () => {
    renderChips();
    expect(screen.queryByRole('button', { name: /Clear all/ })).not.toBeInTheDocument();

    render(
      <FilterChipBar
        filters={{ ...EMPTY_RUN_FILTERS, program: 'FP-MAB-411' }}
        onFiltersChange={vi.fn()}
        onClearAll={vi.fn()}
      />
    );
    expect(screen.getByRole('button', { name: /Clear all/ })).toBeInTheDocument();
  });
});
