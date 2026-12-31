import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { RunsOnboarding } from '@/components/runs-onboarding';
import { RunsNoMatches } from '../runs-empty-state';

vi.mock('echarts-for-react/lib/core', () => ({ default: () => null }));

describe('RunsOnboarding', () => {
  it('guides a file through upload, review and plotting', async () => {
    await renderAt('/', <RunsOnboarding />);
    expect(screen.getByRole('link', { name: 'Upload a file' })).toHaveAttribute('href', '/upload');
    expect(screen.getByText(/50 MiB/)).toBeVisible();
    expect(
      screen.getAllByRole('listitem').map((item) => item.querySelector('h3')?.textContent)
    ).toEqual(['Choose a file', 'Check the readings', 'View the plot']);
  });

  it('opens and removes an example without leaving the empty workspace', async () => {
    const user = userEvent.setup();
    await renderAt('/', <RunsOnboarding />);
    const trigger = screen.getByRole('button', { name: 'Open example project' });
    await user.click(trigger);
    expect(screen.getByRole('dialog')).toHaveTextContent('Simulated data');
    await user.click(await screen.findByRole('button', { name: 'Glucose (g/L)' }));
    await user.click(screen.getByText('Readings · Glucose (g/L)'));
    expect(screen.getByRole('table', { name: 'Glucose' })).toHaveTextContent('19.5 g/L');
    await user.click(screen.getByRole('button', { name: 'Remove example' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(trigger).toHaveFocus();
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
