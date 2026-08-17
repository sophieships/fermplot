import { render, screen } from '@testing-library/react';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { RunStatus, type RunsFilterState } from '../../types';
import { RunsFilters } from '../runs-filters';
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
        onDelete={vi.fn()}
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
    'Delete',
  ])('keeps %s named while its label is shortened below sm', (name) => {
    renderToolbar();

    const button = screen.getByRole('button', { name });
    expect(button).toHaveAttribute('aria-label', name);
    expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
  });

  // Both exports draw the same download glyph, so the format has to survive the
  // label being shortened -- otherwise a phone shows two identical buttons.
  it.each([
    ['Export CSV', 'CSV'],
    ['Export JSON', 'JSON'],
  ])('leaves %s showing its format below sm', (name, format) => {
    renderToolbar();

    const alwaysVisible = [...screen.getByRole('button', { name }).childNodes]
      .filter((node) => node.nodeType === Node.TEXT_NODE)
      .map((node) => node.textContent)
      .join('');
    expect(alwaysVisible).toContain(format);
  });
});

describe('RunsFilters at phone width', () => {
  function renderFilters(overrides: Partial<RunsFilterState> = {}) {
    render(
      <RunsFilters
        filters={{
          status: 'all',
          searchQuery: '',
          program: '',
          site: '',
          modelKey: '',
          anomalyProfile: '',
          tag: '',
          ...overrides,
        }}
        onFiltersChange={vi.fn()}
        groupBy="none"
        onGroupByChange={vi.fn()}
        rangeStart={1}
        rangeEnd={2}
        filteredTotal={2}
        onExport={vi.fn()}
        showExport={true}
      />
    );
  }

  it('wraps the filter row and the export row', () => {
    renderFilters();

    const exportRow = toolbarRow(screen.getByRole('button', { name: 'Export CSV' }));
    expect(exportRow).toHaveClass('flex-wrap');
    const filterRow = toolbarRow(screen.getByRole('button', { name: /More filters/ }));
    expect(filterRow).toHaveClass('sm:flex-wrap');
  });

  it('keeps the export button named while its label is hidden below sm', () => {
    renderFilters();

    const button = screen.getByRole('button', { name: 'Export CSV' });
    expect(button).toHaveAttribute('aria-label', 'Export CSV');
    expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
  });

  // The densest row on the filter bar at 390px, and it only mounts once a filter
  // is active -- a render with no filters never sees it.
  it('wraps the active-filter badges and their clear-all button', () => {
    renderFilters({ status: RunStatus.RUNNING });

    expect(toolbarRow(screen.getByRole('button', { name: /Clear all/ }))).toHaveClass('flex-wrap');
  });
});
