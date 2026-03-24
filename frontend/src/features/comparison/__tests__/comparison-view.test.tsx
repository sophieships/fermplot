import { type RenderOptions, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mockReplace = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: vi.fn() }),
  useSearchParams: () => mockSearchParams,
}));

vi.mock('@/lib/api/endpoints/runs', () => ({
  runsAPI: {
    list: vi.fn(),
  },
}));

import { runsAPI } from '@/lib/api/endpoints/runs';
import ComparisonView from '../comparison-view';

function renderWithProviders(ui: ReactElement, options?: Omit<RenderOptions, 'wrapper'>) {
  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <ThemeProvider attribute="class" defaultTheme="light">
        {children}
      </ThemeProvider>
    );
  }
  return render(ui, { wrapper: Wrapper, ...options });
}

const mockRuns = [
  { id: 1, name: 'Run A', status: 'completed' },
  { id: 2, name: 'Run B', status: 'running' },
  { id: 3, name: 'Run C', status: 'failed' },
];

beforeEach(() => {
  vi.clearAllMocks();
  mockSearchParams = new URLSearchParams();
  vi.mocked(runsAPI.list).mockResolvedValue({
    runs: mockRuns as never,
    total: 3,
    limit: 50,
    offset: 0,
  });
});

describe('ComparisonView', () => {
  it('renders heading', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByText('Compare Runs')).toBeInTheDocument();
  });

  it('renders run selector with search input', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('run-search-input')).toBeInTheDocument();
    });
  });

  it('displays available runs after load', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByText('Run A')).toBeInTheDocument();
      expect(screen.getByText('Run B')).toBeInTheDocument();
      expect(screen.getByText('Run C')).toBeInTheDocument();
    });
  });

  it('filters runs when searching', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => screen.getByText('Run A'));

    await userEvent.type(screen.getByTestId('run-search-input'), 'Run A');

    expect(screen.getByText('Run A')).toBeInTheDocument();
    expect(screen.queryByText('Run B')).not.toBeInTheDocument();
  });

  it('renders alignment mode toggle', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByTestId('alignment-toggle')).toBeInTheDocument();
    expect(screen.getByLabelText('Absolute time')).toBeInTheDocument();
    expect(screen.getByLabelText('Relative time')).toBeInTheDocument();
  });

  it('shows placeholder when no runs selected', async () => {
    renderWithProviders(<ComparisonView />);
    expect(screen.getByText('Select runs from the panel to begin comparison')).toBeInTheDocument();
  });

  it('shows pre-selected runs from URL params', async () => {
    mockSearchParams = new URLSearchParams('runs=1,2');
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: mockRuns as never,
      total: 3,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-runs-chips')).toBeInTheDocument();
    });
  });

  it('shows pre-selected metrics from URL params', async () => {
    mockSearchParams = new URLSearchParams('metrics=pH,DO');
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-metrics-chips')).toBeInTheDocument();
      expect(screen.getByText('pH')).toBeInTheDocument();
      expect(screen.getByText('DO')).toBeInTheDocument();
    });
  });

  it('shows error state when runs fail to load', async () => {
    vi.mocked(runsAPI.list).mockRejectedValue(new Error('Network error'));
    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByText('Network error')).toBeInTheDocument();
    });
  });

  it('calls addRun when a run row is clicked', async () => {
    renderWithProviders(<ComparisonView />);
    await waitFor(() => screen.getByText('Run A'));

    const rows = screen.getAllByTestId('run-selector-row');
    await userEvent.click(rows[0]);

    expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('runs=1'));
  });

  it('removes run chip when X button is clicked', async () => {
    mockSearchParams = new URLSearchParams('runs=1');
    vi.mocked(runsAPI.list).mockResolvedValue({
      runs: mockRuns as never,
      total: 3,
      limit: 50,
      offset: 0,
    });

    renderWithProviders(<ComparisonView />);
    await waitFor(() => {
      expect(screen.getByTestId('selected-runs-chips')).toBeInTheDocument();
    });

    const removeButton = screen.getByLabelText('Remove Run A');
    await userEvent.click(removeButton);

    expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
  });
});
