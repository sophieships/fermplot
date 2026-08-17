import { render, screen } from '@testing-library/react';
import { beforeAll, describe, expect, it, vi } from 'vitest';
import { RunsFilters } from '../runs-filters';
import { SelectionToolbar } from '../selection-toolbar';

// #478, asserted the way #397's run-detail mobile test asserts: happy-dom lays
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

  it.each([
    'Export CSV',
    'Export JSON',
    'Delete',
  ])('keeps %s named while its label is hidden below sm', (name) => {
    renderToolbar();

    const button = screen.getByRole('button', { name });
    expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
  });
});

describe('RunsFilters at phone width', () => {
  function renderFilters() {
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
    expect(button.querySelector('span')).toHaveClass('hidden', 'sm:inline');
  });
});
