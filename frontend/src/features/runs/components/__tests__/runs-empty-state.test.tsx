import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ONBOARDING_STEPS } from '@/lib/onboarding';
import { RunsEmptyState } from '../runs-empty-state';

describe('RunsEmptyState', () => {
  describe('without filters', () => {
    it('lists the onboarding steps in order', () => {
      render(<RunsEmptyState />);

      const steps = screen.getAllByRole('listitem').map((item) => item.textContent);
      expect(steps).toEqual(ONBOARDING_STEPS.map((step, index) => `${index + 1}${step}`));
    });

    it('links the primary action to the upload page and the secondary to compare', () => {
      render(<RunsEmptyState />);

      expect(screen.getByRole('link', { name: /Upload a CSV/ })).toHaveAttribute('href', '/upload');
      expect(screen.getByRole('link', { name: 'See a sample layout' })).toHaveAttribute(
        'href',
        '/analytics/compare'
      );
    });

    it('labels the shortcut hint with the modifier the current platform uses', async () => {
      // happy-dom reports a non-mac user agent, so the Ctrl branch is the one under test.
      render(<RunsEmptyState />);

      expect(await screen.findByText('Ctrl + U')).toBeInTheDocument();
    });

    it('does not offer a clear-filters action', () => {
      render(<RunsEmptyState />);

      expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    });
  });

  describe('with filters', () => {
    it('offers clear filters instead of the onboarding steps', async () => {
      const onClearFilters = vi.fn();
      render(<RunsEmptyState hasFilters onClearFilters={onClearFilters} />);

      expect(screen.queryByRole('link', { name: /Upload a CSV/ })).not.toBeInTheDocument();
      expect(screen.queryByText(ONBOARDING_STEPS[0])).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
      expect(onClearFilters).toHaveBeenCalledTimes(1);
    });
  });
});
