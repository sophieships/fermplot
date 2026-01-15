import { type RenderOptions, render } from '@testing-library/react';
import { ThemeProvider } from 'next-themes';
import type { ReactElement, ReactNode } from 'react';
import { vi } from 'vitest';
import {
  CellLineType,
  type Duration,
  type Experiment,
  ProcessControlType,
  type Run,
  RunStatus,
} from '../types';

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
export function generateTestDuration(): Duration {
  return {
    days: 7,
    hours: 12,
    minutes: 30,
  };
}

export function generateTestRun(overrides: Partial<Run> = {}): Run {
  const baseRun: Run = {
    id: `test-run-${Math.random().toString(36).substr(2, 9)}`,
    runNumber: `BPR-2024-${Math.floor(Math.random() * 999)
      .toString()
      .padStart(3, '0')}`,
    experimentId: 'test-exp-1',
    experimentName: 'Test Experiment',
    status: RunStatus.COMPLETED,
    startTime: new Date('2024-01-15T08:00:00Z'),
    endTime: new Date('2024-01-22T20:30:00Z'),
    duration: generateTestDuration(),
    cellLine: CellLineType.CHO_K1,
    processControl: ProcessControlType.AUTOMATED,
    vesselVolume: 50,
    measurements: [],
    metadata: {
      operator: 'Test Operator',
      notes: 'Test notes',
      tags: ['test'],
    },
  };

  return { ...baseRun, ...overrides };
}

function getTestStatus(index: number): RunStatus {
  const statuses = [RunStatus.RUNNING, RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.PENDING];
  return statuses[index % 4];
}

function getTestExperimentName(index: number): string {
  const names = ['Experiment A', 'Experiment B', 'Experiment C'];
  return names[index % 3];
}

export function generateTestRuns(count: number, overrides: Partial<Run> = {}): Run[] {
  return Array.from({ length: count }, (_, index) =>
    generateTestRun({
      id: `test-run-${index + 1}`,
      runNumber: `BPR-2024-${(index + 1).toString().padStart(3, '0')}`,
      experimentName: getTestExperimentName(index),
      status: getTestStatus(index),
      cellLine: index % 2 === 0 ? CellLineType.CHO_K1 : CellLineType.CHO_DG44,
      ...overrides,
    })
  );
}

export function generateTestExperiments(): Experiment[] {
  return [
    {
      id: 'test-exp-1',
      name: 'Test Experiment A',
      description: 'Test experiment description A',
      runCount: 5,
      startDate: new Date('2024-01-01'),
      endDate: new Date('2024-01-31'),
      protocol: 'TEST-PROT-001',
    },
    {
      id: 'test-exp-2',
      name: 'Test Experiment B',
      description: 'Test experiment description B',
      runCount: 8,
      startDate: new Date('2024-02-01'),
      endDate: new Date('2024-02-28'),
      protocol: 'TEST-PROT-002',
    },
    {
      id: 'test-exp-3',
      name: 'Test Experiment C',
      description: 'Test experiment description C',
      runCount: 3,
      startDate: new Date('2024-03-01'),
      protocol: 'TEST-PROT-003',
    },
  ];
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

// Helper to create mock AG Grid cell renderer params
// This is needed because GroupHeaderRenderer extends ICellRendererParams
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function createMockCellRendererParams<T, R = any>(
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
