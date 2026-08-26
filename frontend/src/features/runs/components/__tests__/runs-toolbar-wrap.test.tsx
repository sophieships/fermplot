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

  // #478, and again in #570: laid out on one unbreakable line the bar is 601px wide with
  // three runs selected, and at 375 that gave the *page* a horizontal scrollbar the moment
  // a checkbox was ticked. `max-w-full` bounds it to the content column it is positioned
  // in and `flex-wrap` gives the overflow somewhere to go; the height has to be a minimum
  // rather than 46 exactly, or the second row is clipped instead of shown.
  it('wraps its rows instead of overflowing them', () => {
    renderToolbar(3);

    const bar = screen.getByTestId('runs-selection-toolbar');
    expect(bar).toHaveClass('flex-wrap', 'max-w-full', 'min-h-[46px]');
    expect(bar.className).not.toMatch(/(?:^|\s)h-\[46px\]/);
  });

  // Two spans -- "3 runs selected" and "of 12 Compare allows" -- cost 110px a phone does
  // not have, so the cap is stated inside the count instead of beside it.
  it('states the compare cap inside the count', () => {
    renderToolbar(3);

    const bar = screen.getByTestId('runs-selection-toolbar');
    expect(bar).toHaveTextContent('3 of 12 selected');
  });

  // The `aria-label` is asserted directly, not through `getByRole`'s name: happy-dom
  // applies no CSS, so the `hidden sm:inline` half of a label is still visible to the
  // accessible-name computation and a query by name resolves from it.
  it.each(['Export CSV', 'Archive'])(
    'keeps %s named while its label goes quiet below sm',
    (name) => {
      renderToolbar();

      const button = screen.getByRole('button', { name });
      expect(button).toHaveAttribute('aria-label', name);
      expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
    }
  );

  // Export's glyph is a bare download arrow, so the format has to survive the label
  // being shortened — otherwise a phone shows a button that could mean anything.
  it('leaves Export CSV showing its format below sm', () => {
    renderToolbar();

    const button = screen.getByRole('button', { name: 'Export CSV' });
    const hidden = [...button.querySelectorAll('.hidden')].map((node) => node.textContent).join('');
    expect(button.textContent).toContain('CSV');
    expect(hidden).not.toContain('CSV');
  });

  // One Tab stop, arrow keys inside: a bar that appears under the reader's hands must not
  // add five stops to every traversal of the page.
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
