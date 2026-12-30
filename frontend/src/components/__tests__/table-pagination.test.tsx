import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TablePagination } from '../table-pagination';

describe('TablePagination', () => {
  it.each([
    ['there is nothing to page through', 0],
    ['the whole listing is on one page', 25],
  ])('stays out of the way when %s', (_case, total) => {
    const { container } = render(
      <TablePagination offset={0} limit={25} total={total} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('still shows a way back from an offset past a listing that shrank', () => {
    render(
      <TablePagination offset={50} limit={25} total={10} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(screen.getByRole('button', { name: /Previous/ })).toBeEnabled();
  });

  it.each([
    [0, 'Page 1 of 25', /Previous/, /Next/],
    [600, 'Page 25 of 25', /Next/, /Previous/],
  ])(
    'reports the position at offset %i and disables the edge it is on',
    (offset, position, atEdge, away) => {
      render(
        <TablePagination
          offset={offset}
          limit={25}
          total={619}
          onOffsetChange={vi.fn()}
          label="Pages"
        />
      );

      expect(screen.getByText(position)).toBeInTheDocument();
      expect(screen.getByRole('button', { name: atEdge })).toBeDisabled();
      expect(screen.getByRole('button', { name: away })).toBeEnabled();
    }
  );

  it('steps a page at a time, and never past the start', async () => {
    const onOffsetChange = vi.fn();
    const { rerender } = render(
      <TablePagination
        offset={25}
        limit={25}
        total={619}
        onOffsetChange={onOffsetChange}
        label="Pages"
      />
    );

    await userEvent.click(screen.getByRole('button', { name: /Next/ }));
    expect(onOffsetChange).toHaveBeenLastCalledWith(50);

    await userEvent.click(screen.getByRole('button', { name: /Previous/ }));
    expect(onOffsetChange).toHaveBeenLastCalledWith(0);

    rerender(
      <TablePagination
        offset={10}
        limit={25}
        total={619}
        onOffsetChange={onOffsetChange}
        label="Pages"
      />
    );
    await userEvent.click(screen.getByRole('button', { name: /Previous/ }));
    expect(onOffsetChange).toHaveBeenLastCalledWith(0);
  });

  it('names the nav so more than one paged table can share a screen', () => {
    render(
      <TablePagination
        offset={0}
        limit={25}
        total={50}
        onOffsetChange={vi.fn()}
        label="Run library pages"
      />
    );

    expect(screen.getByRole('navigation', { name: 'Run library pages' })).toBeInTheDocument();
  });
});
