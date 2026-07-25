import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RunsViewErrorBoundary } from '../runs-view-error-boundary';
import { renderWithProviders } from './test-utils';

// Suppress console.error output for expected error boundary calls
const originalError = console.error;
beforeEach(() => {
  console.error = vi.fn();
});
afterEach(() => {
  console.error = originalError;
});

function ThrowingComponent({ message }: { message: string }): never {
  throw new Error(message);
}

function NormalComponent() {
  return <div>Normal content</div>;
}

describe('RunsViewErrorBoundary', () => {
  it('renders children when there is no error', () => {
    renderWithProviders(
      <RunsViewErrorBoundary>
        <NormalComponent />
      </RunsViewErrorBoundary>
    );
    expect(screen.getByText('Normal content')).toBeInTheDocument();
  });

  it('shows fallback UI when a child throws', () => {
    renderWithProviders(
      <RunsViewErrorBoundary>
        <ThrowingComponent message="Render failed" />
      </RunsViewErrorBoundary>
    );
    expect(screen.getByText('Something went wrong')).toBeInTheDocument();
    expect(screen.getByText('Render failed')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
  });

  it('offers a reload instead of a retry when a lazy chunk failed', async () => {
    const user = userEvent.setup();
    const reload = vi.fn();
    const original = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...original, reload },
    });

    try {
      renderWithProviders(
        <RunsViewErrorBoundary>
          <ThrowingComponent message="Loading chunk 4821 failed." />
        </RunsViewErrorBoundary>
      );

      // Resetting cannot recover a memoized chunk rejection, so the retry is gone.
      expect(screen.queryByRole('button', { name: /try again/i })).not.toBeInTheDocument();
      await user.click(screen.getByRole('button', { name: /reload/i }));
      expect(reload).toHaveBeenCalledOnce();
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });

  it('resets error state when Try Again is clicked', async () => {
    const user = userEvent.setup();

    // Use a ref-backed toggle so children stop throwing after reset
    let shouldThrow = true;
    function ToggleComponent() {
      if (shouldThrow) throw new Error('Crash');
      return <div>Normal content</div>;
    }

    renderWithProviders(
      <RunsViewErrorBoundary>
        <ToggleComponent />
      </RunsViewErrorBoundary>
    );

    expect(screen.getByText('Something went wrong')).toBeInTheDocument();

    shouldThrow = false;
    await user.click(screen.getByRole('button', { name: /try again/i }));

    expect(screen.getByText('Normal content')).toBeInTheDocument();
    expect(screen.queryByText('Something went wrong')).not.toBeInTheDocument();
  });
});
