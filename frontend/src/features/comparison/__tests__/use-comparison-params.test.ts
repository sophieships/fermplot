import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mockReplace = vi.fn();
const mockPush = vi.fn();
let mockSearchParams = new URLSearchParams();

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: mockReplace, push: mockPush }),
  useSearchParams: () => mockSearchParams,
}));

import { useComparisonParams } from '../hooks/use-comparison-params';

beforeEach(() => {
  vi.clearAllMocks();
  mockSearchParams = new URLSearchParams();
});

describe('useComparisonParams', () => {
  describe('parsing from URL', () => {
    it('returns empty state when no params', () => {
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.selectedRunIds).toEqual([]);
      expect(result.current.selectedMetrics).toEqual([]);
      expect(result.current.alignmentMode).toBe('absolute');
      expect(result.current.viewMode).toBe('overlay');
    });

    it('parses run IDs from URL', () => {
      mockSearchParams = new URLSearchParams('runs=1,2,3');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.selectedRunIds).toEqual(['1', '2', '3']);
    });

    it('parses metrics from URL', () => {
      mockSearchParams = new URLSearchParams('metrics=pH,DO,Temperature');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.selectedMetrics).toEqual(['pH', 'DO', 'Temperature']);
    });

    it('parses alignment mode relative from URL', () => {
      mockSearchParams = new URLSearchParams('align=relative');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.alignmentMode).toBe('relative');
    });

    it('defaults alignment mode to absolute for unknown value', () => {
      mockSearchParams = new URLSearchParams('align=unknown');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.alignmentMode).toBe('absolute');
    });

    it('parses full state from URL', () => {
      mockSearchParams = new URLSearchParams('runs=1,2&metrics=pH,DO&align=relative&view=grid');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.selectedRunIds).toEqual(['1', '2']);
      expect(result.current.selectedMetrics).toEqual(['pH', 'DO']);
      expect(result.current.alignmentMode).toBe('relative');
      expect(result.current.viewMode).toBe('grid');
    });

    it('handles empty runs param gracefully', () => {
      mockSearchParams = new URLSearchParams('runs=');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.selectedRunIds).toEqual([]);
    });
  });

  describe('compatibility mode and context', () => {
    it('defaults to warn with empty context', () => {
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.compatibilityMode).toBe('warn');
      expect(result.current.eventAnchor).toBe('');
      expect(result.current.phaseFilter).toBe('');
      expect(result.current.requestedUnit).toBe('');
    });

    it('parses every context param from the URL', () => {
      mockSearchParams = new URLSearchParams(
        'mode=strict&anchor=inoculation&phase=production&unit=g%2FL'
      );
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.compatibilityMode).toBe('strict');
      expect(result.current.eventAnchor).toBe('inoculation');
      expect(result.current.phaseFilter).toBe('production');
      expect(result.current.requestedUnit).toBe('g/L');
    });

    it('rejects an unknown compatibility mode instead of forwarding it', () => {
      mockSearchParams = new URLSearchParams('mode=lenient');
      const { result } = renderHook(() => useComparisonParams());
      expect(result.current.compatibilityMode).toBe('warn');
    });

    it('omits the default warn mode from the URL', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setCompatibilityMode('warn');
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
    });

    it('serializes strict mode', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setCompatibilityMode('strict');
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?mode=strict');
    });

    it('serializes and trims the context fields', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setContext({
          eventAnchor: '  inoculation ',
          phaseFilter: 'production',
          requestedUnit: '',
        });
      });
      const call = mockReplace.mock.calls[0][0] as string;
      expect(call).toContain('anchor=inoculation');
      expect(call).toContain('phase=production');
      expect(call).not.toContain('unit=');
    });
  });

  describe('updateParams', () => {
    it('serializes run IDs to URL', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.updateParams({ selectedRunIds: ['1', '2'] });
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?runs=1%2C2');
    });

    it('omits default absolute alignment from URL', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.updateParams({ selectedRunIds: ['1'], alignmentMode: 'absolute' });
      });
      const call = mockReplace.mock.calls[0][0] as string;
      expect(call).not.toContain('align=');
    });

    it('includes relative alignment in URL', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.updateParams({ alignmentMode: 'relative' });
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?align=relative');
    });

    it('navigates to bare path when all params are empty/default', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.updateParams({
          selectedRunIds: [],
          selectedMetrics: [],
          alignmentMode: 'absolute',
          viewMode: 'overlay',
        });
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
    });

    it('serializes temporary grid view flag', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.updateParams({ viewMode: 'grid' });
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?view=grid');
    });
  });

  describe('addRun', () => {
    it('adds a run ID to the URL', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.addRun('42');
      });
      expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('runs=42'));
    });

    it('does not add duplicate run ID', () => {
      mockSearchParams = new URLSearchParams('runs=42');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.addRun('42');
      });
      expect(mockReplace).not.toHaveBeenCalled();
    });
  });

  describe('removeRun', () => {
    it('removes a run ID from the URL', () => {
      mockSearchParams = new URLSearchParams('runs=1,2,3');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.removeRun('2');
      });
      const call = mockReplace.mock.calls[0][0] as string;
      // After removing '2', only '1' and '3' should remain
      expect(call).toContain('runs=');
      const params = new URLSearchParams(call.split('?')[1]);
      expect(params.get('runs')?.split(',')).toEqual(['1', '3']);
    });

    it('removes last run and produces clean URL', () => {
      mockSearchParams = new URLSearchParams('runs=5');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.removeRun('5');
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare');
    });
  });

  describe('toggleMetric', () => {
    it('adds a metric when not present', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.toggleMetric('pH');
      });
      expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('metrics=pH'));
    });

    it('removes a metric when already present', () => {
      mockSearchParams = new URLSearchParams('metrics=pH,DO');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.toggleMetric('pH');
      });
      const call = mockReplace.mock.calls[0][0] as string;
      expect(call).toContain('metrics=DO');
      expect(call).not.toContain('pH');
    });
  });

  describe('setAlignmentMode', () => {
    it('sets relative alignment mode', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setAlignmentMode('relative');
      });
      expect(mockReplace).toHaveBeenCalledWith(expect.stringContaining('align=relative'));
    });

    it('sets absolute alignment mode (removes align param)', () => {
      mockSearchParams = new URLSearchParams('align=relative');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setAlignmentMode('absolute');
      });
      const call = mockReplace.mock.calls[0][0] as string;
      expect(call).not.toContain('align=');
    });
  });

  describe('setViewMode', () => {
    it('sets grid view mode', () => {
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setViewMode('grid');
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?view=grid');
    });

    it('sets overlay view mode and preserves other params', () => {
      mockSearchParams = new URLSearchParams('runs=1,2&metrics=pH&view=grid');
      const { result } = renderHook(() => useComparisonParams());
      act(() => {
        result.current.setViewMode('overlay');
      });
      expect(mockReplace).toHaveBeenCalledWith('/analytics/compare?runs=1%2C2&metrics=pH');
    });
  });
});
