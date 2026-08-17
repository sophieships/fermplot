import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import AnalyticsPage from '../page';

// The summary below the notice is an async server component with its own coverage
// (features/analytics/__tests__/analytics-view.test.tsx); this file is about what a legacy
// `?file=` link gets now that #472 has moved analysis onto the run page.
vi.mock('@/features/analytics/analytics-view', () => ({
  default: () => <div data-testid="analytics-summary-stub">Workspace summary</div>,
}));

describe('AnalyticsPage file-id retirement', () => {
  it('tells a legacy ?file= link where analysis went', async () => {
    render(await AnalyticsPage({ searchParams: Promise.resolve({ file: 'file-1' }) }));

    const notice = screen.getByTestId('file-analysis-retired-notice');
    expect(notice).toHaveTextContent('Analysis now lives on the run page.');
    expect(screen.getByRole('link', { name: 'Open a run' })).toHaveAttribute('href', '/runs');
    // The parameter no longer renders any analysis of that file.
    expect(screen.getByTestId('analytics-summary-stub')).toBeInTheDocument();
  });

  it('shows no notice without the parameter', async () => {
    render(await AnalyticsPage({ searchParams: Promise.resolve({}) }));

    expect(screen.queryByTestId('file-analysis-retired-notice')).not.toBeInTheDocument();
    expect(screen.getByTestId('analytics-summary-stub')).toBeInTheDocument();
  });
});
