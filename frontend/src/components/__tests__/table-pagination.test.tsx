import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TablePagination } from '../table-pagination';

describe('TablePagination', () => {
  it('renders nothing when there is nothing to page through', () => {
    const { container } = render(
      <TablePagination offset={0} limit={25} total={0} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('stays out of the way when the whole listing is on one page', () => {
    const { container } = render(
      <TablePagination offset={0} limit={25} total={25} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('still shows a way back from an offset past a listing that shrank', () => {
    // A filter can cut the total under one page while the caller is on page 3; hiding the
    // control there would strand the table empty.
    render(
      <TablePagination offset={50} limit={25} total={10} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(screen.getByRole('button', { name: /Previous/ })).toBeEnabled();
  });

  it('reports the position in the listing and disables the edge it is on', () => {
    render(
      <TablePagination offset={0} limit={25} total={619} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(screen.getByText('Page 1 of 25')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Previous/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Next/ })).toBeEnabled();
  });

  it('disables Next on the last page, however partial it is', () => {
    render(
      <TablePagination offset={600} limit={25} total={619} onOffsetChange={vi.fn()} label="Pages" />
    );

    expect(screen.getByText('Page 25 of 25')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Next/ })).toBeDisabled();
    expect(screen.getByRole('button', { name: /Previous/ })).toBeEnabled();
  });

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

    // An offset that is not a whole number of pages must still not walk off the front.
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
