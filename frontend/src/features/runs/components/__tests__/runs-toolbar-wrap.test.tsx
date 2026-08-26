import { render, screen } from '@testing-library/react';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { EMPTY_RUN_FILTERS, RunStatus, type RunsFilterState } from '../../types';
import { FilterChipBar } from '../filter-chip-bar';
import { SelectionToolbar } from '../selection-toolbar';

// #478, asserted the way #397's run-detail mobile assertions do (they live in
// `features/comparison/__tests__/entry-points.test.tsx`): happy-dom lays
// nothing out, so `scrollWidth` reads 0 for every element and an overflow
// assertion against it would pass whatever the classes said. What can be pinned
// is that these rows are allowed to wrap, and that a button whose label goes
// quiet below `sm` still has a name.

// Radix's Select drives its trigger with the pointer-capture APIs happy-dom
// does not implement.
beforeAll(() => {
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.setPointerCapture = vi.fn();
  Element.prototype.releasePointerCapture = vi.fn();
  Element.prototype.scrollIntoView = vi.fn();
});

/** The flex row a button sits in. */
function toolbarRow(button: HTMLElement): HTMLElement {
  const row = button.parentElement;
  if (!row) throw new Error('the button is not in a row');
  return row;
}

describe('SelectionToolbar at phone width', () => {
  function renderToolbar() {
    render(
      <SelectionToolbar
        selectedCount={2}
        onClearSelection={vi.fn()}
        onExport={vi.fn()}
        onCompare={vi.fn()}
        onArchive={vi.fn()}
      />
    );
  }

  it('wraps its rows instead of overflowing them', () => {
    renderToolbar();

    const actions = toolbarRow(screen.getByRole('button', { name: 'Export CSV' }));
    expect(actions).toHaveClass('flex-wrap');
    expect(actions.parentElement).toHaveClass('flex-wrap');
  });

  // The `aria-label` is asserted directly, not through `getByRole`'s name: happy-dom
  // applies no CSS, so the `hidden sm:inline` half of a label is still visible to the
  // accessible-name computation and a query by name resolves from it. Deleting every
  // `aria-label` this pass added left this file green until this line existed.
  it.each([
    'Export CSV',
    'Export JSON',
    'Archive',
  ])('keeps %s named while its label goes quiet below sm', (name) => {
    renderToolbar();

    const button = screen.getByRole('button', { name });
    expect(button).toHaveAttribute('aria-label', name);
    // The label a wide viewport shows and the name a screen reader always hears
    // are the same string. happy-dom applies no CSS, so `textContent` is the wide
    // label -- which is exactly what has to equal the `aria-label`.
    expect(button.textContent?.trim()).toBe(name);
    expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
  });

  // Both exports draw the same download glyph, so the format has to survive the
  // label being shortened -- otherwise a phone shows two identical buttons.
  it.each([
    ['Export CSV', 'CSV'],
    ['Export JSON', 'JSON'],
  ])('leaves %s showing its format below sm', (name, format) => {
    renderToolbar();

    // The format has to be somewhere that is not inside the half that hides, so
    // this asks where the text sits rather than which node holds it.
    const button = screen.getByRole('button', { name });
    const hidden = [...button.querySelectorAll('.hidden')].map((node) => node.textContent).join('');
    expect(button.textContent).toContain(format);
    expect(hidden).not.toContain(format);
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

  // Eight filters can be active at once, and the bar is the one row on this screen
  // that grows without bound, so it has to wrap rather than overflow at 390px.
  it('wraps the chips and the add button', () => {
    renderChips({ status: [RunStatus.RUNNING] });

    expect(screen.getByTestId('runs-filter-chips')).toHaveClass('flex-wrap');
  });

  // The chip is the only place an applied filter is visible now, so its three parts
  // have to read as a sentence: attribute, operator, value.
  it('spells a status filter as attribute, operator and value', () => {
    renderChips({ status: [RunStatus.COMPLETED] });

    const chip = screen.getByTestId('filter-chip-status');
    expect(chip).toHaveTextContent('Status');
    expect(chip).toHaveTextContent('is');
    expect(chip).toHaveTextContent('Completed');
    expect(screen.queryByText('completed')).not.toBeInTheDocument();
  });

  it('says "is any of" once a status filter holds more than one status', () => {
    renderChips({ status: [RunStatus.COMPLETED, RunStatus.FAILED] });

    const chip = screen.getByTestId('filter-chip-status');
    expect(chip).toHaveTextContent('is any of');
    expect(chip).toHaveTextContent('Completed, Failed');
  });

  // The × is an icon button, so its name is the only thing that says which of eight
  // chips it removes.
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
