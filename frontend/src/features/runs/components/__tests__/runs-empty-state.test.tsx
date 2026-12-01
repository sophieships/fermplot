import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { RunsNoMatches } from '../runs-empty-state';
import { RunsOnboarding } from '../runs-onboarding';

describe('RunsOnboarding', () => {
  it('offers exactly one way out: the upload page', async () => {
    await renderAt('/', <RunsOnboarding />);

    expect(screen.getByRole('link', { name: /Upload a file/ })).toHaveAttribute('href', '/upload');
    expect(screen.getAllByRole('link')).toHaveLength(1);
  });

  it('names the three steps between a file and a plot, in order', async () => {
    await renderAt('/', <RunsOnboarding />);

    expect(screen.getAllByRole('listitem').map((item) => item.textContent?.slice(0, 20))).toEqual([
      '1Upload a fileBiorea',
      '2Review mappingsConf',
      '3Plot, compare, anal',
    ]);
  });

  it('names the upload size cap in IEC units', async () => {
    await renderAt('/', <RunsOnboarding />);

    expect(
      screen.getByText('Bioreactor, ambr 250 or analyser export, up to 50 MiB.')
    ).toBeInTheDocument();
  });

  it('does not offer a clear-filters action', async () => {
    await renderAt('/', <RunsOnboarding />);

    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
  });
});

describe('RunsNoMatches', () => {
  it('offers clear filters instead of the upload path', async () => {
    const onClearFilters = vi.fn();
    await renderAt('/', <RunsNoMatches onClearFilters={onClearFilters} />);

    expect(screen.queryByRole('link', { name: /Upload a file/ })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(onClearFilters).toHaveBeenCalledTimes(1);
  });

  it('names the nearest match when the list can find one', async () => {
    await renderAt(
      '/',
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
