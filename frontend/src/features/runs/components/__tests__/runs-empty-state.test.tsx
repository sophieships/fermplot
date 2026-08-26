import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { RunsNoMatches } from '../runs-empty-state';
import { RunsOnboarding } from '../runs-onboarding';

// The two empty states answer different questions, and the split is the point: an empty
// workspace has nothing to filter, and a filtered-to-nothing list has nothing to upload.
describe('RunsOnboarding', () => {
  it('offers exactly one way out: the upload page', () => {
    render(<RunsOnboarding />);

    expect(screen.getByRole('link', { name: /Upload a CSV/ })).toHaveAttribute('href', '/upload');
    expect(screen.getAllByRole('link')).toHaveLength(1);
  });

  it('names the three steps between a file and a plot, in order', () => {
    render(<RunsOnboarding />);

    expect(screen.getAllByRole('listitem').map((item) => item.textContent?.slice(0, 20))).toEqual([
      '1Upload a CSVBioreac',
      '2Review mappingsConf',
      '3Plot, compare, anal',
    ]);
  });

  it('does not offer a clear-filters action', () => {
    render(<RunsOnboarding />);

    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
  });
});

describe('RunsNoMatches', () => {
  it('offers clear filters instead of the upload path', async () => {
    const onClearFilters = vi.fn();
    render(<RunsNoMatches onClearFilters={onClearFilters} />);

    expect(screen.queryByRole('link', { name: /Upload a CSV/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(onClearFilters).toHaveBeenCalledTimes(1);
  });

  // A dead end that says only "nothing found" leaves the reader guessing which of five
  // chips to loosen; naming the nearest thing the workspace does hold points at one.
  it('names the nearest match when the list can find one', () => {
    render(
      <RunsNoMatches
        onClearFilters={vi.fn()}
        nearestMatch="The nearest is 9.87 g/L, in fp-pen-820_basel_0996."
      />
    );

    expect(
      screen.getByText('The nearest is 9.87 g/L, in fp-pen-820_basel_0996.')
    ).toBeInTheDocument();
  });
});
