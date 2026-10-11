import { createTestQueryClient } from '@/__tests__/query-client';
import { type RenderOptions, render, screen } from '@testing-library/react';
import { QueryClientProvider } from '@tanstack/react-query';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { vi } from 'vitest';
import { RunStatus } from '@/lib/run-status';
import { type RunView } from '../types';

Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: vi.fn().mockImplementation((query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })),
});

Object.defineProperty(window, 'IntersectionObserver', {
  writable: true,
  value: vi.fn().mockImplementation(() => ({
    observe: vi.fn(),
    unobserve: vi.fn(),
    disconnect: vi.fn(),
  })),
});

Object.defineProperty(window.URL, 'createObjectURL', {
  writable: true,
  value: vi.fn(() => 'mock-object-url'),
});

Object.defineProperty(window.URL, 'revokeObjectURL', {
  writable: true,
  value: vi.fn(),
});

interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
  initialTheme?: string;
}

export function renderWithProviders(ui: ReactElement, options: CustomRenderOptions = {}) {
  const { initialTheme = 'light', ...renderOptions } = options;
  // A client per render: a shared client would carry one case's cached references into the next.
  const queryClient = createTestQueryClient();

  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <QueryClientProvider client={queryClient}>
        <ThemeProvider attribute="class" defaultTheme={initialTheme}>
          {children}
        </ThemeProvider>
      </QueryClientProvider>
    );
  }

  return render(ui, { wrapper: Wrapper, ...renderOptions });
}

export function generateTestRun(overrides: Partial<RunView> = {}): RunView {
  const baseRun: RunView = {
    id: `test-run-${Math.random().toString(36).substr(2, 9)}`,
    name: `BPR-2024-${Math.floor(Math.random() * 999)
      .toString()
      .padStart(3, '0')}`,
    status: RunStatus.COMPLETED,
    startTime: new Date('2024-01-15T08:00:00Z'),
    endTime: new Date('2024-01-22T20:30:00Z'),
    createdAt: new Date('2024-01-14T10:00:00Z'),
    experimentId: 'test-exp-1',
    tags: [],
  };

  return { ...baseRun, ...overrides };
}

function getTestStatus(index: number): RunStatus {
  const statuses = [RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.PENDING];
  return statuses[index % 4];
}

export function generateTestRuns(count: number, overrides: Partial<RunView> = {}): RunView[] {
  return Array.from({ length: count }, (_, index) =>
    generateTestRun({
      id: `test-run-${index + 1}`,
      name: `BPR-2024-${(index + 1).toString().padStart(3, '0')}`,
      experimentId: `test-exp-${(index % 3) + 1}`,
      status: getTestStatus(index),
      ...overrides,
    })
  );
}

export function dataRows(): HTMLElement[] {
  return screen.getAllByRole('row').filter((row) => row.id.startsWith('runs-row-'));
}

export function runCheckbox(name: string): HTMLElement {
  return screen.getByRole('checkbox', { name: `Select ${name}` });
}

export { renderWithProviders as render };
export * from '@testing-library/react';
export { default as userEvent } from '@testing-library/user-event';
