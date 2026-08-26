import { act, renderHook } from '@testing-library/react';
import { ThemeProvider } from 'next-themes';
import type React from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { generateTestRun, generateTestRuns, mockFileDownload } from './test-utils';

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

import { processStatusMeta, QUALITY_META, RUN_STATUS_META, runStatusMeta } from '@/lib/status';
import { useRunsFilters } from '../hooks/use-runs-filters';
import { useRunsSelection } from '../hooks/use-runs-selection';
import { exportRuns, sanitizeCsvCell } from '../lib/export';
import { type ExportOptions, RunStatus, type RunView } from '../types';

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
  let mockRuns: RunView[];

  beforeEach(() => {
    // Mock alert for export tests
    global.alert = vi.fn();

    mockRuns = generateTestRuns(20);
    // Add diverse properties for filtering tests
    mockRuns[0].status = RunStatus.COMPLETED;
    mockRuns[1].status = RunStatus.RUNNING;
    mockRuns[2].status = RunStatus.FAILED;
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
      // Selected run details remain cached when the visible server page changes.
      expect(result.current.selectedRuns).toHaveLength(2);
    });

    it('ignores stale selected nodes from an off-page grid', () => {
      const { result, rerender } = renderHookWithProviders(({ runs }) => useRunsSelection(runs), {
        initialProps: { runs: mockRuns.slice(0, 2) },
      });

      act(() => {
        result.current.updateSelection(new Set(['test-run-1']));
      });
      rerender({ runs: mockRuns.slice(2, 4) });
      act(() => {
        result.current.clearSelection();
        result.current.updateSelection(new Set(['test-run-1', 'test-run-3']));
      });

      expect(result.current.selectedRunIds).toEqual(new Set(['test-run-3']));
    });
  });

  describe('useRunsFilters Hook', () => {
    it('should initialize with default filters', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters());

      expect(result.current.filters.status).toEqual([]);
      expect(result.current.filters.searchQuery).toBe('');
      expect(result.current.hasActiveFilters).toBe(false);
      expect(result.current.debouncedSearch).toBe('');
    });

    it('should capture a server status filter', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters());

      act(() => {
        result.current.updateFilters({ status: [RunStatus.COMPLETED] });
      });

      expect(result.current.filters.status).toEqual([RunStatus.COMPLETED]);
      expect(result.current.hasActiveFilters).toBe(true);
    });

    it('should capture a server search query', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters());

      act(() => {
        result.current.updateFilters({ searchQuery: 'BPR-2024-001' });
      });

      expect(result.current.filters.searchQuery).toBe('BPR-2024-001');
      expect(result.current.hasActiveFilters).toBe(true);
    });

    it('should clear filters', () => {
      const { result } = renderHookWithProviders(() => useRunsFilters());

      // First apply some filters
      act(() => {
        result.current.updateFilters({
          status: [RunStatus.COMPLETED],
          searchQuery: 'test',
        });
      });

      expect(result.current.hasActiveFilters).toBe(true);

      // Then clear them
      act(() => {
        result.current.clearFilters();
      });

      expect(result.current.filters.status).toEqual([]);
      expect(result.current.filters.searchQuery).toBe('');
      expect(result.current.filters.program).toBe('');
      expect(result.current.hasActiveFilters).toBe(false);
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
      const options: ExportOptions = { format: 'csv' };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
      expect(mockDownload.download).toContain('.csv');
    });

    it('should export runs as JSON', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 2);
      const options: ExportOptions = { format: 'json' };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
      expect(mockDownload.download).toContain('.json');
    });

    it('should handle export with metadata', async () => {
      const mockDownload = mockFileDownload();
      const testRuns = mockRuns.slice(0, 1);
      const options: ExportOptions = { format: 'csv' };

      await exportRuns(testRuns, options);

      expect(mockDownload.click).toHaveBeenCalled();
    });

    it('should throw when runs array is empty', async () => {
      const options: ExportOptions = { format: 'csv' };

      await expect(exportRuns([], options)).rejects.toThrow('No runs to export');
    });

    describe('CSV cell escaping', () => {
      async function exportAndGetCSV(run: RunView): Promise<string> {
        let capturedBlob: Blob | null = null;
        vi.mocked(URL.createObjectURL).mockImplementationOnce((blob) => {
          capturedBlob = blob as Blob;
          return 'mock-url';
        });
        mockFileDownload();
        await exportRuns([run], { format: 'csv' });
        return capturedBlob ? await (capturedBlob as Blob).text() : '';
      }

      it('quotes cells containing commas', async () => {
        const run = generateTestRun({ name: 'a,b' });
        const csv = await exportAndGetCSV(run);
        expect(csv).toContain('"a,b"');
      });

      it('escapes double quotes inside cells', async () => {
        const run = generateTestRun({ name: 'a"b' });
        const csv = await exportAndGetCSV(run);
        expect(csv).toContain('"a""b"');
      });

      it('quotes cells containing newlines', async () => {
        const run = generateTestRun({ name: 'a\nb' });
        const csv = await exportAndGetCSV(run);
        expect(csv).toContain('"a\nb"');
      });

      it('quotes cells with mixed special chars', async () => {
        const run = generateTestRun({ name: 'a,"b"\nc' });
        const csv = await exportAndGetCSV(run);
        expect(csv).toContain('"a,""b""\nc"');
      });

      it('neutralises a formula-leading run name end to end', async () => {
        const run = generateTestRun({ name: "=cmd|'/c calc'!A1" });
        const csv = await exportAndGetCSV(run);
        expect(csv).toContain("'=cmd|'/c calc'!A1");
      });
    });

    // Mirrors `safe_cell` (backend/app/services/csv_safety.py), which the #184 bundle
    // writes its CSVs through: the same cell has to come out the same way from either.
    describe('CSV formula-injection guard', () => {
      it.each([
        ["=cmd|'/c calc'!A1", "'=cmd|'/c calc'!A1"],
        ['+1+1', "'+1+1"],
        ['-2+3', "'-2+3"],
        ['@SUM(A1)', "'@SUM(A1)"],
        ['\tSUM(A1)', "'\tSUM(A1)"],
        // Quoted as well as prefixed: a bare CR would otherwise end the record.
        ['\rSUM(A1)', '"\'\rSUM(A1)"'],
        // A leading space does not stop a spreadsheet evaluating what follows it.
        ['  =1+1', "'  =1+1"],
      ])('prefixes %j', (cell, expected) => {
        expect(sanitizeCsvCell(cell)).toBe(expected);
      });

      it('prefixes and quotes a cell that needs both', () => {
        expect(sanitizeCsvCell('=A1,B2')).toBe('"\'=A1,B2"');
      });

      it.each([
        'BPR-2024-001',
        'completed',
        // Signed and exponent-bearing numbers are data: prefixing them would corrupt the
        // value the guard exists to protect.
        '-5',
        '+1.5',
        '-1e-3',
      ])('leaves %j untouched', (cell) => {
        expect(sanitizeCsvCell(cell)).toBe(cell);
      });

      it.each([
        ['a,b', '"a,b"'],
        ['a"b', '"a""b"'],
        ['a\nb', '"a\nb"'],
        // csv.writer quotes on either half of its \r\n line terminator; so must this.
        ['a\rb', '"a\rb"'],
      ])('still quotes %j, which needs no prefix', (cell, expected) => {
        expect(sanitizeCsvCell(cell)).toBe(expected);
      });

      it('prefixes and quote-doubles a cell that needs all three', () => {
        expect(sanitizeCsvCell('="a"')).toBe('"\'=""a"""');
      });

      // The numeric exemption is deliberately strict: anything a spreadsheet would not read
      // as a plain number keeps its tick. "-1,000" also earns quotes for its comma.
      it.each([
        ['-1,000', '"\'-1,000"'],
        ['-inf', "'-inf"],
      ])('still ticks %j, which is not a plain number', (cell, expected) => {
        expect(sanitizeCsvCell(cell)).toBe(expected);
      });
    });
  });

  describe('Status Utilities', () => {
    describe('RUN_STATUS_META', () => {
      it.each([
        [RunStatus.DRAFT, 'Draft', 'text-status-neutral', 'dashed'],
        [RunStatus.PENDING, 'Pending', 'text-warning', 'solid'],
        [RunStatus.RUNNING, 'Running', 'text-status-running', 'solid'],
        [RunStatus.COMPLETED, 'Completed', 'text-success', 'solid'],
        [RunStatus.FAILED, 'Failed', 'text-error', 'solid'],
        [RunStatus.ABORTED, 'Aborted', 'text-status-aborted', 'solid'],
        [RunStatus.ARCHIVED, 'Archived', 'text-status-neutral', 'solid'],
      ])('maps %s to a labelled token pair', (status, label, textClass, border) => {
        const meta = RUN_STATUS_META[status];
        expect(meta.label).toBe(label);
        expect(meta.textClass).toBe(textClass);
        expect(meta.border).toBe(border);
      });

      it('covers every member of RunStatus', () => {
        expect(Object.keys(RUN_STATUS_META).sort()).toEqual(Object.values(RunStatus).sort());
      });

      it('names tokens, never raw Tailwind palette colours', () => {
        for (const meta of Object.values(RUN_STATUS_META)) {
          expect(`${meta.textClass} ${meta.bgClass}`).not.toMatch(
            /(green|red|amber|blue|yellow|orange|emerald|slate|gray)-\d/
          );
        }
      });
    });

    describe('runStatusMeta', () => {
      it('falls back to the neutral token for a status no schema vouches for', () => {
        const meta = runStatusMeta('unknown');
        expect(meta.label).toBe('Unknown');
        expect(meta.textClass).toBe('text-status-neutral');
      });
    });

    describe('processStatusMeta', () => {
      it.each([
        ['completed', 'Completed', 'text-success'],
        ['applied', 'Completed', 'text-success'],
        ['failed', 'Failed', 'text-error'],
        ['reversed', 'Reversed', 'text-status-neutral'],
        ['processing', 'Processing', 'text-status-running'],
      ])('maps the job/curation state %s onto the run tokens', (status, label, textClass) => {
        const meta = processStatusMeta(status);
        expect(meta.label).toBe(label);
        expect(meta.textClass).toBe(textClass);
      });

      it('humanizes an unmapped state rather than printing a raw enum', () => {
        expect(processStatusMeta('needs_review').label).toBe('Needs review');
      });
    });

    describe('QUALITY_META', () => {
      it('gives every quality flag a glyph as well as a label', () => {
        for (const meta of Object.values(QUALITY_META)) {
          expect(meta.glyph).not.toBe('');
          expect(meta.label).not.toBe('');
        }
      });
    });
  });
});
