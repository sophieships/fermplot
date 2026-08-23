import '@testing-library/jest-dom';
import React from 'react';
import { vi } from 'vitest';

// Make React globally available
global.React = React;

// Global test setup configuration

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
  RowApiModule: {},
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
    const [selectedRows, setSelectedRows] = React.useState<Set<string>>(new Set());
    const selectedRowsRef = React.useRef(selectedRows);
    const isMultiRowSelection =
      rowSelection === 'multiple' ||
      (typeof rowSelection === 'object' && rowSelection?.mode === 'multiRow');

    const isSelectableRow = (row: { rowType?: string }) => {
      if (row.rowType !== 'data') return false;
      if (typeof rowSelection === 'object' && rowSelection?.isRowSelectable) {
        return rowSelection.isRowSelectable({ data: row });
      }
      return true;
    };

    const showsSelectionCheckbox = (row: { rowType?: string; data?: { id: string } }) => {
      if (!(isMultiRowSelection && row.data?.id && isSelectableRow(row))) return false;
      if (typeof rowSelection !== 'object') return true;
      if (rowSelection.checkboxes === false) return false;
      if (typeof rowSelection.checkboxes === 'function') {
        return rowSelection.checkboxes({ data: row, node: { data: row } });
      }
      return true;
    };

    const selectedNodesFor = (selected: Set<string>) =>
      rowData
        ?.filter((row: { data?: { id: string } }) => {
          const rowId = row.data?.id;
          return rowId ? selected.has(rowId) : false;
        })
        .map((row: { data?: { id: string } }) => ({ data: row })) || [];

    const mockGridApi = React.useMemo(
      () => ({
        destroy: vi.fn(),
        setGridOption: vi.fn(),
        getDisplayedRowCount: vi.fn(() => rowData?.length || 0),
        getSelectedRows: vi.fn(
          () =>
            rowData?.filter((row: { data?: { id: string } }) => {
              const rowId = row.data?.id;
              return rowId ? selectedRowsRef.current.has(rowId) : false;
            }) || []
        ),
        getSelectedNodes: vi.fn(
          () =>
            rowData
              ?.filter((row: { data?: { id: string } }) => {
                const rowId = row.data?.id;
                return rowId ? selectedRowsRef.current.has(rowId) : false;
              })
              .map((row: { data?: { id: string } }) => ({ data: row })) || []
        ),
        setRowData: vi.fn(),
        forEachNode: vi.fn((callback) => {
          rowData?.forEach((data: unknown) => {
            callback({ data });
          });
        }),
        refreshCells: vi.fn(),
        sizeColumnsToFit: vi.fn(),
        autoSizeAllColumns: vi.fn(),
        autoSizeColumns: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }),
      [rowData]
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
        selectedRowsRef.current = newSelected;
        onSelectionChanged?.({ selectedNodes: selectedNodesFor(newSelected) });
        return newSelected;
      });
    };

    const handleHeaderCheckboxChange = (checked: boolean) => {
      const dataRows = rowData?.filter(isSelectableRow) || [];
      const nextSelected: Set<string> = checked
        ? new Set(
            dataRows
              .map((row: { data?: { id: string } }) => row.data?.id)
              .filter((id: string | undefined): id is string => Boolean(id))
          )
        : new Set();
      selectedRowsRef.current = nextSelected;
      setSelectedRows(nextSelected);
      onSelectionChanged?.({ selectedNodes: selectedNodesFor(nextSelected) });
    };

    const gridHeader =
      isMultiRowSelection &&
      (typeof rowSelection !== 'object' || rowSelection.headerCheckbox !== false)
        ? React.createElement(
            'div',
            { 'data-testid': 'grid-header' },
            React.createElement('input', {
              type: 'checkbox',
              'data-testid': 'header-checkbox',
              onChange: (event: React.ChangeEvent<HTMLInputElement>) =>
                handleHeaderCheckboxChange(event.target.checked),
            })
          )
        : null;

    const gridRows =
      rowData?.map(
        (
          row: {
            rowType?: string;
            data?: { id: string; name?: string };
            id?: string;
            groupName?: string;
          },
          index: number
        ) => {
          const isDataRow = row.rowType === 'data';
          const rowId = row.data?.id || row.id || String(index);
          const dataRowId = row.data?.id;
          const rowCheckbox =
            isDataRow && dataRowId && showsSelectionCheckbox(row)
              ? React.createElement('input', {
                  type: 'checkbox',
                  'data-testid': `row-checkbox-${rowId}`,
                  checked: selectedRows.has(dataRowId),
                  onChange: (event: React.ChangeEvent<HTMLInputElement>) =>
                    handleCheckboxChange(dataRowId, event.target.checked),
                })
              : null;

          return React.createElement(
            'div',
            { key: rowId, 'data-testid': `grid-row-${rowId}` },
            rowCheckbox,
            React.createElement(
              'span',
              { 'data-testid': `row-content-${rowId}` },
              isDataRow && dataRowId
                ? React.createElement('a', { href: `/runs/${dataRowId}` }, row.data?.name)
                : row.groupName
            )
          );
        }
      ) ?? [];

    return React.createElement(
      'div',
      { 'data-testid': 'ag-grid-mock', 'data-row-count': rowData?.length || 0 },
      gridHeader,
      React.createElement('div', { 'data-testid': 'grid-content' }, ...gridRows)
    );
  }),
}));

// Mock ResizeObserver
global.ResizeObserver = vi.fn().mockImplementation(() => ({
  observe: vi.fn(),
  unobserve: vi.fn(),
  disconnect: vi.fn(),
}));

// A test file may opt into `// @vitest-environment node` (the middleware runs
// there and happy-dom drops the `cookie` header); this setup still loads for
// it, so everything that touches `window` is guarded.
const hasWindow = typeof window !== 'undefined';

// Mock window.matchMedia
if (hasWindow)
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

// Mock IntersectionObserver
global.IntersectionObserver = vi.fn().mockImplementation(() => ({
  observe: vi.fn(),
  unobserve: vi.fn(),
  disconnect: vi.fn(),
}));

// Mock requestAnimationFrame
global.requestAnimationFrame = vi.fn((cb) =>
  setTimeout(cb, 0)
) as unknown as typeof requestAnimationFrame;
global.cancelAnimationFrame = vi.fn() as unknown as typeof cancelAnimationFrame;

// Mock scrollTo
if (hasWindow) window.scrollTo = vi.fn();

// Mock console methods to reduce test noise (optional)
// vi.spyOn(console, 'warn').mockImplementation(() => {});
// vi.spyOn(console, 'error').mockImplementation(() => {});

// Mock localStorage
const localStorageMock = {
  getItem: vi.fn(),
  setItem: vi.fn(),
  removeItem: vi.fn(),
  clear: vi.fn(),
};
if (hasWindow)
  Object.defineProperty(window, 'localStorage', {
    value: localStorageMock,
  });

// Mock sessionStorage
const sessionStorageMock = {
  getItem: vi.fn(),
  setItem: vi.fn(),
  removeItem: vi.fn(),
  clear: vi.fn(),
};
if (hasWindow)
  Object.defineProperty(window, 'sessionStorage', {
    value: sessionStorageMock,
  });

// Don't mock setTimeout/setInterval globally as it interferes with testing-library
// Individual tests can mock them if needed

// Export cleanup function for tests that need it
export function resetAllMocks() {
  vi.clearAllMocks();
  localStorageMock.getItem.mockClear();
  localStorageMock.setItem.mockClear();
  localStorageMock.removeItem.mockClear();
  localStorageMock.clear.mockClear();
  sessionStorageMock.getItem.mockClear();
  sessionStorageMock.setItem.mockClear();
  sessionStorageMock.removeItem.mockClear();
  sessionStorageMock.clear.mockClear();
}
