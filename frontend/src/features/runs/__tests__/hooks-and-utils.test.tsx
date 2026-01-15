import { act, renderHook } from '@testing-library/react';
import { ThemeProvider } from 'next-themes';
import type React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { generateTestRuns, mockFileDownload } from './test-utils';

// Set up DOM for tests
beforeEach(() => {
  // Ensure we have a DOM container for renderHook
  if (!document.body) {
    document.body = document.createElement('body');
  }
});

// Custom renderHook wrapper with providers
function renderHookWithProviders<TProps, TResult>(
  hook: (props: TProps) => TResult,
  options?: { initialProps?: TProps }
) {
  const wrapper = ({ children }: { children: React.ReactNode }) => (
    <ThemeProvider attribute="class" defaultTheme="light">
      {children}
    </ThemeProvider>
  );

  return renderHook(hook, { wrapper, ...options });
}

import { useRunsFilters } from '../hooks/use-runs-filters';
import { useRunsSelection } from '../hooks/use-runs-selection';
import { exportRuns } from '../lib/export';
import { formatDuration, getStatusColor } from '../lib/mock-data';
import {
  CellLineType,
  type ExportOptions,
  ProcessControlType,
  type Run,
  RunStatus,
} from '../types';

// Mock Next.js router for useRunsFilters tests
vi.mock('next/navigation', () => ({
  useRouter: () => ({
    push: vi.fn(),
    replace: vi.fn(),
    back: vi.fn(),
    forward: vi.fn(),
    refresh: vi.fn(),
    prefetch: vi.fn(),
  }),
  usePathname: () => '/runs',
  useSearchParams: () => new URLSearchParams(),
}));

describe('Hooks and Utilities Tests', () => {
  let mockRuns: Run[];

  beforeEach(() => {
    // Mock alert for export tests
    global.alert = vi.fn();

    mockRuns = generateTestRuns(20);
    // Add diverse properties for filtering tests
    mockRuns[0].status = RunStatus.COMPLETED;
    mockRuns[1].status = RunStatus.RUNNING;
    mockRuns[2].status = RunStatus.FAILED;
    mockRuns[3].cellLine = CellLineType.CHO_K1;
    mockRuns[4].cellLine = CellLineType.CHO_DG44;
    mockRuns[5].processControl = ProcessControlType.AUTOMATED;
    mockRuns[6].processControl = ProcessControlType.MANUAL;
  });

  describe('useRunsSelection Hook', () => {
    it('should initialize with empty selection', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      expect(result.current.selectedRunIds.size).toBe(0);
      expect(result.current.selectedRuns).toEqual([]);
      expect(result.current.selectionCount).toBe(0);
      expect(result.current.isAllSelected).toBe(false);
      expect(result.current.isIndeterminate).toBe(false);
    });

    it('should handle single run selection', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      act(() => {
        result.current.toggleRunSelection('test-run-1');
      });

      expect(result.current.selectedRunIds.has('test-run-1')).toBe(true);
      expect(result.current.selectionCount).toBe(1);
      expect(result.current.selectedRuns).toHaveLength(1);
      expect(result.current.selectedRuns[0].id).toBe('test-run-1');
      expect(result.current.isIndeterminate).toBe(true);
    });

    it('should handle multiple run selection', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      act(() => {
        result.current.toggleRunSelection('test-run-1');
        result.current.toggleRunSelection('test-run-2');
        result.current.toggleRunSelection('test-run-3');
      });

      expect(result.current.selectionCount).toBe(3);
      expect(result.current.selectedRunIds.has('test-run-1')).toBe(true);
      expect(result.current.selectedRunIds.has('test-run-2')).toBe(true);
      expect(result.current.selectedRunIds.has('test-run-3')).toBe(true);
      expect(result.current.isIndeterminate).toBe(true);
    });

    it('should handle select all functionality', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      act(() => {
        result.current.selectAll(mockRuns.map((run) => run.id));
      });

      expect(result.current.selectionCount).toBe(mockRuns.length);
      expect(result.current.isAllSelected).toBe(true);
      expect(result.current.isIndeterminate).toBe(false);
    });

    it('should handle clear selection', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      // First select some runs
      act(() => {
        result.current.toggleRunSelection('test-run-1');
        result.current.toggleRunSelection('test-run-2');
      });

      expect(result.current.selectionCount).toBe(2);

      // Then clear selection
      act(() => {
        result.current.clearSelection();
      });

      expect(result.current.selectionCount).toBe(0);
      expect(result.current.selectedRunIds.size).toBe(0);
      expect(result.current.isAllSelected).toBe(false);
      expect(result.current.isIndeterminate).toBe(false);
    });

    it('should handle toggle run selection (select and unselect)', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      // Select a run
      act(() => {
        result.current.toggleRunSelection('test-run-1');
      });

      expect(result.current.selectedRunIds.has('test-run-1')).toBe(true);

      // Unselect the same run
      act(() => {
        result.current.toggleRunSelection('test-run-1');
      });

      expect(result.current.selectedRunIds.has('test-run-1')).toBe(false);
      expect(result.current.selectionCount).toBe(0);
    });

    it('should update selection with new set', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection(mockRuns));

      const newSelection = new Set(['test-run-5', 'test-run-6', 'test-run-7']);

      act(() => {
        result.current.updateSelection(newSelection);
      });

      expect(result.current.selectedRunIds).toEqual(newSelection);
      expect(result.current.selectionCount).toBe(3);
    });

    it('should handle empty runs array', () => {
      const { result } = renderHookWithProviders(() => useRunsSelection([]));

      expect(result.current.isAllSelected).toBe(false);
      expect(result.current.isIndeterminate).toBe(false);
      expect(result.current.selectedRuns).toEqual([]);
    });

    it('should handle selection when runs change', () => {
      const initialRuns = mockRuns.slice(0, 5);
      const { result, rerender } = renderHookWithProviders(({ runs }) => useRunsSelection(runs), {
        initialProps: { runs: initialRuns },
      });

      // Select some runs
      act(() => {
        result.current.toggleRunSelection('test-run-1');
        result.current.toggleRunSelection('test-run-2');
      });

      expect(result.current.selectionCount).toBe(2);

      // Change the runs array
      const newRuns = mockRuns.slice(2, 7);
      rerender({ runs: newRuns });

      // Selection should be maintained for runs that still exist
      expect(result.current.selectedRunIds.has('test-run-1')).toBe(true);
      expect(result.current.selectedRunIds.has('test-run-2')).toBe(true);
      // But selectedRuns should only include runs that exist in new array (none in this case)
      expect(result.current.selectedRuns).toHaveLength(0); // test-run-1 and test-run-2 don't exist in new array
    });
  });

  describe('useRunsFilters Hook', () => {
    it('should initialize with default filters', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      expect(result.current.filters.status).toBe('all');
      expect(result.current.filters.cellLine).toBe('all');
      expect(result.current.filters.processControl).toBe('all');
      expect(result.current.filters.searchQuery).toBe('');
      expect(result.current.hasActiveFilters).toBe(false);
      expect(result.current.filteredRuns).toHaveLength(mockRuns.length);
      expect(result.current.totalCount).toBe(mockRuns.length);
      expect(result.current.filteredCount).toBe(mockRuns.length);
    });

    it('should filter by status', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      act(() => {
        result.current.updateFilters({ status: RunStatus.COMPLETED });
      });

      expect(result.current.filters.status).toBe(RunStatus.COMPLETED);
      expect(result.current.hasActiveFilters).toBe(true);
      expect(result.current.filteredRuns.every((run) => run.status === RunStatus.COMPLETED)).toBe(
        true
      );
      expect(result.current.filteredCount).toBeLessThan(result.current.totalCount);
    });

    it('should filter by cell line', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      act(() => {
        result.current.updateFilters({ cellLine: CellLineType.CHO_K1 });
      });

      expect(result.current.filters.cellLine).toBe(CellLineType.CHO_K1);
      expect(result.current.hasActiveFilters).toBe(true);
      expect(result.current.filteredRuns.every((run) => run.cellLine === CellLineType.CHO_K1)).toBe(
        true
      );
    });

    it('should filter by process control', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      act(() => {
        result.current.updateFilters({ processControl: ProcessControlType.AUTOMATED });
      });

      expect(result.current.filters.processControl).toBe(ProcessControlType.AUTOMATED);
      expect(result.current.hasActiveFilters).toBe(true);
      expect(
        result.current.filteredRuns.every(
          (run) => run.processControl === ProcessControlType.AUTOMATED
        )
      ).toBe(true);
    });

    it('should filter by search query', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      act(() => {
        result.current.updateFilters({ searchQuery: 'BPR-2024-001' });
      });

      expect(result.current.filters.searchQuery).toBe('BPR-2024-001');
      expect(result.current.hasActiveFilters).toBe(true);
      expect(
        result.current.filteredRuns.every((run) => run.runNumber.includes('BPR-2024-001'))
      ).toBe(true);
    });

    it('should combine multiple filters', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      act(() => {
        result.current.updateFilters({
          status: RunStatus.COMPLETED,
          cellLine: CellLineType.CHO_K1,
        });
      });

      expect(result.current.hasActiveFilters).toBe(true);
      expect(
        result.current.filteredRuns.every(
          (run) => run.status === RunStatus.COMPLETED && run.cellLine === CellLineType.CHO_K1
        )
      ).toBe(true);
    });

    it('should clear filters', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters(mockRuns));

      // First apply some filters
      act(() => {
        result.current.updateFilters({
          status: RunStatus.COMPLETED,
          cellLine: CellLineType.CHO_K1,
          searchQuery: 'test',
        });
      });

      expect(result.current.hasActiveFilters).toBe(true);

      // Then clear them
      act(() => {
        result.current.clearFilters();
      });

      expect(result.current.filters.status).toBe('all');
      expect(result.current.filters.cellLine).toBe('all');
      expect(result.current.filters.processControl).toBe('all');
      expect(result.current.filters.searchQuery).toBe('');
      expect(result.current.hasActiveFilters).toBe(false);
      expect(result.current.filteredRuns).toHaveLength(mockRuns.length);
    });
  });

  describe('Export Utilities', () => {
    beforeEach(() => {
      // Reset all mocks before each test
      vi.clearAllMocks();
    });

    it('should export runs as CSV', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 3);
      const options: ExportOptions = {
        format: 'csv',
        includeMetadata: true,
        includeMeasurements: false,
      };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
      expect(mockDownload.download).toContain('.csv');
    });

    it('should export runs as JSON', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 2);
      const options: ExportOptions = {
        format: 'json',
        includeMetadata: false,
        includeMeasurements: true,
      };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
      expect(mockDownload.download).toContain('.json');
    });

    it('should handle export with metadata', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 1);
      const options: ExportOptions = {
        format: 'csv',
        includeMetadata: true,
        includeMeasurements: false,
      };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
    });

    it('should handle export with measurements', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 1);
      const options: ExportOptions = {
        format: 'json',
        includeMetadata: false,
        includeMeasurements: true,
        measurementCodes: ['od_600', 'ph'],
      };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
    });

    it('should handle empty runs array', async () => {
      const options: ExportOptions = {
        format: 'csv',
        includeMetadata: true,
        includeMeasurements: false,
      };

      await exportRuns([], options);

      expect(global.alert).toHaveBeenCalledWith('No runs to export');
    });
  });

  describe('Mock Data Utilities', () => {
    describe('formatDuration', () => {
      it('should format duration correctly', () => {
        const duration = { days: 7, hours: 12, minutes: 30 };
        const formatted = formatDuration(duration);

        expect(formatted).toBe('7d 12h 30m');
      });

      it('should handle zero values', () => {
        const duration = { days: 0, hours: 0, minutes: 0 };
        const formatted = formatDuration(duration);

        expect(formatted).toBe('0d 0h 0m');
      });

      it('should handle large values', () => {
        const duration = { days: 365, hours: 23, minutes: 59 };
        const formatted = formatDuration(duration);

        expect(formatted).toBe('365d 23h 59m');
      });
    });

    describe('getStatusColor', () => {
      it('should return correct color for completed status', () => {
        const color = getStatusColor(RunStatus.COMPLETED);
        expect(color).toContain('green');
      });

      it('should return correct color for running status', () => {
        const color = getStatusColor(RunStatus.RUNNING);
        expect(color).toContain('blue');
      });

      it('should return correct color for failed status', () => {
        const color = getStatusColor(RunStatus.FAILED);
        expect(color).toContain('red');
      });

      it('should return correct color for aborted status', () => {
        const color = getStatusColor(RunStatus.ABORTED);
        expect(color).toContain('orange');
      });

      it('should return correct color for pending status', () => {
        const color = getStatusColor(RunStatus.PENDING);
        expect(color).toContain('gray');
      });

      it('should handle unknown status', () => {
        const color = getStatusColor('unknown' as RunStatus);
        expect(color).toContain('gray');
      });
    });
  });
});
