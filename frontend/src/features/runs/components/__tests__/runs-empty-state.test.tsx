import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { ONBOARDING_STEPS } from '@/lib/onboarding';
import { RunsEmptyState } from '../runs-empty-state';

describe('RunsEmptyState', () => {
  describe('without filters', () => {
    it('offers exactly one way out: the upload page', () => {
      render(<RunsEmptyState />);

      expect(screen.getByRole('link', { name: /Upload a CSV/ })).toHaveAttribute('href', '/upload');
      expect(screen.getAllByRole('link')).toHaveLength(1);
    });

    it('leaves the first-run walkthrough to Help rather than restating it here', () => {
      render(<RunsEmptyState />);

      expect(screen.queryByText(ONBOARDING_STEPS[0])).not.toBeInTheDocument();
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
    it('offers clear filters instead of the upload path', async () => {
      const onClearFilters = vi.fn();
      render(<RunsEmptyState hasFilters onClearFilters={onClearFilters} />);

      expect(screen.queryByRole('link', { name: /Upload a CSV/ })).not.toBeInTheDocument();

      await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
      expect(onClearFilters).toHaveBeenCalledTimes(1);
    });
  });
});
