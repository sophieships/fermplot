import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { FeatureErrorBoundary } from '../feature-error-boundary';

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

describe('FeatureErrorBoundary', () => {
  it('renders children when there is no error', async () => {
    await renderAt(
      '/runs',
      <FeatureErrorBoundary featureName="Runs">
        <div>Normal content</div>
      </FeatureErrorBoundary>
    );
    expect(screen.getByText('Normal content')).toBeInTheDocument();
  });

  it('names the feature and offers a way back when a child throws', async () => {
    const { router } = await renderAt(
      '/runs',
      <FeatureErrorBoundary featureName="Runs">
        <ThrowingComponent message="Render failed" />
      </FeatureErrorBoundary>
    );
    expect(screen.getByText('Runs is temporarily unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();

    await userEvent.click(screen.getByRole('button', { name: 'Dashboard' }));
    await waitFor(() => expect(router.state.location.href).toBe('/'));
    expect(router.history.length).toBe(2);
  });

  it('offers a reload instead of a retry when a lazy chunk failed', async () => {
    const reload = vi.fn();
    const original = window.location;
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...original, reload },
    });

    try {
      await renderAt(
        '/runs',
        <FeatureErrorBoundary featureName="Runs">
          <ThrowingComponent message="Failed to fetch dynamically imported module: /assets/x.js" />
        </FeatureErrorBoundary>
      );

      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
      await userEvent.click(screen.getByRole('button', { name: 'Reload' }));
      expect(reload).toHaveBeenCalledOnce();
    } finally {
      Object.defineProperty(window, 'location', { configurable: true, value: original });
    }
  });

  it('renders the children again when Retry is clicked', async () => {
    let shouldThrow = true;
    function ToggleComponent() {
      if (shouldThrow) throw new Error('Crash');
      return <div>Normal content</div>;
    }

    await renderAt(
      '/runs',
      <FeatureErrorBoundary featureName="Runs">
        <ToggleComponent />
      </FeatureErrorBoundary>
    );

    shouldThrow = false;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(screen.getByText('Normal content')).toBeInTheDocument();
  });
});
