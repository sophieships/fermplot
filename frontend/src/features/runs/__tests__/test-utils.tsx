import { type RenderOptions, render } from '@testing-library/react';
import { ThemeProvider } from 'next-themes';
import type { ReactElement } from 'react';
import React from 'react';
import { vi } from 'vitest';
import {
  CellLineType,
  type Duration,
  type Experiment,
  ProcessControlType,
  type Run,
  RunStatus,
} from '../types';

// Mock AG Grid modules
vi.mock('ag-grid-community', () => ({
  ModuleRegistry: {
    registerModules: vi.fn(),
    __getRegisteredModules: vi.fn(() => []),
  },
  ClientSideRowModelModule: {},
  ValidationModule: {},
  CellStyleModule: {},
  TextFilterModule: {},
  NumberFilterModule: {},
  DateFilterModule: {},
  ExternalFilterModule: {},
  RowStyleModule: {},
  TooltipModule: {},
  RowSelectionModule: {},
  PaginationModule: {},
  ColumnAutoSizeModule: {},
  AllCommunityModule: {},
  themeBalham: {
    withPart: vi.fn(() => 'theme-dark'),
  },
  colorSchemeDark: {},
  createGrid: vi.fn(() => ({
    destroy: vi.fn(),
    setGridOption: vi.fn(),
    getDisplayedRowCount: vi.fn(() => 20),
    getSelectedRows: vi.fn(() => []),
    setRowData: vi.fn(),
    getSelectedNodes: vi.fn(() => []),
    forEachNode: vi.fn(),
    refreshCells: vi.fn(),
    sizeColumnsToFit: vi.fn(),
    autoSizeAllColumns: vi.fn(),
    autoSizeColumns: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  })),
  GridApi: vi.fn(),
  ColumnApi: vi.fn(),
}));

vi.mock('ag-grid-react', () => ({
  AgGridReact: vi.fn(({ onGridReady, onSelectionChanged, rowData, rowSelection }) => {
    // Mock AG Grid React component with selection simulation
    const [selectedRows, setSelectedRows] = React.useState(new Set());

    const mockGridApi = React.useMemo(
      () => ({
        destroy: vi.fn(),
        setGridOption: vi.fn(),
        getDisplayedRowCount: vi.fn(() => rowData?.length || 0),
        getSelectedRows: vi.fn(
          () =>
            rowData?.filter((row: { data?: { id: string } }) => selectedRows.has(row.data?.id)) ||
            []
        ),
        getSelectedNodes: vi.fn(
          () =>
            rowData
              ?.filter((row: { data?: { id: string } }) => selectedRows.has(row.data?.id))
              .map((row: { data?: { id: string } }) => ({ data: row })) || []
        ),
        setRowData: vi.fn(),
        forEachNode: vi.fn(),
        refreshCells: vi.fn(),
        sizeColumnsToFit: vi.fn(),
        autoSizeAllColumns: vi.fn(),
        autoSizeColumns: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }),
      [rowData, selectedRows]
    );

    // Simulate grid ready event
    React.useEffect(() => {
      if (onGridReady) {
        onGridReady({ api: mockGridApi, columnApi: {} });
      }
    }, [onGridReady, mockGridApi]);

    const handleCheckboxChange = (rowId: string, checked: boolean) => {
      setSelectedRows((prev) => {
        const newSelected = new Set(prev);
        if (checked) {
          newSelected.add(rowId);
        } else {
          newSelected.delete(rowId);
        }

        // Trigger selection change callback
        if (onSelectionChanged) {
          onSelectionChanged();
        }

        return newSelected;
      });
    };

    const handleHeaderCheckboxChange = (checked: boolean) => {
      const dataRows = rowData?.filter((row: { rowType?: string }) => row.rowType === 'data') || [];
      setSelectedRows(
        checked
          ? new Set(dataRows.map((row: { data?: { id: string } }) => row.data?.id))
          : new Set()
      );

      if (onSelectionChanged) {
        onSelectionChanged();
      }
    };

    return (
      <div data-testid="ag-grid-mock" data-row-count={rowData?.length || 0}>
        {rowSelection === 'multiple' && (
          <div data-testid="grid-header">
            <input
              type="checkbox"
              data-testid="header-checkbox"
              onChange={(e) => handleHeaderCheckboxChange(e.target.checked)}
            />
          </div>
        )}
        <div data-testid="grid-content">
          {rowData?.map(
            (
              row: {
                rowType?: string;
                data?: { id: string; runNumber?: string };
                id?: string;
                groupName?: string;
              },
              index: number
            ) => {
              const isDataRow = row.rowType === 'data';
              const rowId = row.data?.id || row.id || String(index);

              return (
                <div key={rowId} data-testid={`grid-row-${rowId}`}>
                  {isDataRow && rowSelection === 'multiple' && row.data?.id && (
                    <input
                      type="checkbox"
                      data-testid={`row-checkbox-${rowId}`}
                      checked={selectedRows.has(row.data.id)}
                      onChange={(e) => handleCheckboxChange(row.data!.id, e.target.checked)}
                    />
                  )}
                  <span data-testid={`row-content-${rowId}`}>
                    {isDataRow ? row.data?.runNumber : row.groupName}
                  </span>
                </div>
              );
            }
          )}
        </div>
      </div>
    );
  }),
}));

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

  function Wrapper({ children }: { children: React.ReactNode }) {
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

export function generateTestRuns(count: number, overrides: Partial<Run> = {}): Run[] {
  return Array.from({ length: count }, (_, index) =>
    generateTestRun({
      id: `test-run-${index + 1}`,
      runNumber: `BPR-2024-${(index + 1).toString().padStart(3, '0')}`,
      experimentName:
        index % 3 === 0 ? 'Experiment A' : index % 3 === 1 ? 'Experiment B' : 'Experiment C',
      status:
        index % 4 === 0
          ? RunStatus.RUNNING
          : index % 4 === 1
            ? RunStatus.COMPLETED
            : index % 4 === 2
              ? RunStatus.FAILED
              : RunStatus.PENDING,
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
