import { type RenderOptions, render } from '@testing-library/react';
import type { ICellRendererParams } from 'ag-grid-community';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { vi } from 'vitest';
import { RunStatus, type RunView } from '../types';

// Mock browser APIs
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

// Mock file download
Object.defineProperty(window.URL, 'createObjectURL', {
  writable: true,
  value: vi.fn(() => 'mock-object-url'),
});

Object.defineProperty(window.URL, 'revokeObjectURL', {
  writable: true,
  value: vi.fn(),
});

// Create custom render function with providers
interface CustomRenderOptions extends Omit<RenderOptions, 'wrapper'> {
  initialTheme?: string;
}

export function renderWithProviders(ui: ReactElement, options: CustomRenderOptions = {}) {
  const { initialTheme = 'light', ...renderOptions } = options;

  function Wrapper({ children }: { children: ReactNode }) {
    return (
      <ThemeProvider attribute="class" defaultTheme={initialTheme}>
        {children}
      </ThemeProvider>
    );
  }

  return render(ui, { wrapper: Wrapper, ...renderOptions });
}

// Mock data generators for testing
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

// Helper functions for common test scenarios
export function getByTestId(container: HTMLElement, testId: string) {
  const element = container.querySelector(`[data-testid="${testId}"]`);
  if (!element) {
    throw new Error(`Element with testId "${testId}" not found`);
  }
  return element;
}

export function getAllByTestId(container: HTMLElement, testId: string) {
  return Array.from(container.querySelectorAll(`[data-testid="${testId}"]`));
}

export function findCheckboxes(container: HTMLElement) {
  return Array.from(container.querySelectorAll('input[type="checkbox"]'));
}

export function findButtons(container: HTMLElement) {
  return Array.from(container.querySelectorAll('button'));
}

// Mock implementations for common functions
export function mockFileDownload() {
  const mockElement = {
    click: vi.fn(),
    href: '',
    download: '',
    style: { display: '' },
  };

  vi.spyOn(document, 'createElement').mockReturnValue(mockElement as unknown as HTMLAnchorElement);
  vi.spyOn(document.body, 'appendChild').mockImplementation(
    () => mockElement as unknown as HTMLAnchorElement
  );
  vi.spyOn(document.body, 'removeChild').mockImplementation(
    () => mockElement as unknown as HTMLAnchorElement
  );

  return mockElement;
}

type MockCellRendererParams<T> = ICellRendererParams<T> & {
  data: T;
  onToggleGroup?: (groupKey: string) => void;
};

// Helper to create mock AG Grid cell renderer params
// This is needed because GroupHeaderRenderer extends ICellRendererParams
export function createMockCellRendererParams<T, R = MockCellRendererParams<T>>(
  data: T,
  overrides: Record<string, unknown> = {}
): R {
  return {
    data,
    value: null,
    valueFormatted: null,
    node: { id: 'mock-node' },
    colDef: {},
    column: null,
    api: {},
    context: {},
    eGridCell: document.createElement('div'),
    eParentOfValue: document.createElement('div'),
    getValue: vi.fn(),
    setValue: vi.fn(),
    formatValue: vi.fn(),
    refreshCell: vi.fn(),
    registerRowDragger: vi.fn(),
    setTooltip: vi.fn(),
    ...overrides,
  } as R;
}

// Export the custom render as the default render
export { renderWithProviders as render };
export * from '@testing-library/react';
export { default as userEvent } from '@testing-library/user-event';
