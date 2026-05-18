'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo } from 'react';

export type AlignmentMode = 'absolute' | 'relative';
export type ComparisonViewMode = 'overlay' | 'grid';

export interface ComparisonParams {
  selectedRunIds: string[];
  selectedMetrics: string[];
  alignmentMode: AlignmentMode;
  viewMode: ComparisonViewMode;
}

function parseIds(value: string | null): string[] {
  if (!value) return [];
  return [
    ...new Set(
      value
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean)
    ),
  ];
}

function parseAlignmentMode(value: string | null): AlignmentMode {
  return value === 'relative' ? 'relative' : 'absolute';
}

function parseViewMode(value: string | null): ComparisonViewMode {
  return value === 'grid' ? 'grid' : 'overlay';
}

function serializeParams(params: ComparisonParams): URLSearchParams {
  const search = new URLSearchParams();
  if (params.selectedRunIds.length > 0) search.set('runs', params.selectedRunIds.join(','));
  if (params.selectedMetrics.length > 0) search.set('metrics', params.selectedMetrics.join(','));
  if (params.alignmentMode !== 'absolute') search.set('align', params.alignmentMode);
  if (params.viewMode !== 'overlay') search.set('view', params.viewMode);
  return search;
}

export function useComparisonParams() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const params: ComparisonParams = useMemo(
    () => ({
      selectedRunIds: parseIds(searchParams.get('runs')),
      selectedMetrics: parseIds(searchParams.get('metrics')),
      alignmentMode: parseAlignmentMode(searchParams.get('align')),
      viewMode: parseViewMode(searchParams.get('view')),
    }),
    [searchParams]
  );

  const updateParams = useCallback(
    (updates: Partial<ComparisonParams>) => {
      const merged = { ...params, ...updates };
      // Normalize: deduplicate and remove empty strings
      merged.selectedRunIds = [...new Set(merged.selectedRunIds.filter(Boolean))];
      merged.selectedMetrics = [...new Set(merged.selectedMetrics.filter(Boolean))];
      const next = serializeParams(merged);
      const qs = next.toString();
      router.replace(qs ? `/analytics/compare?${qs}` : '/analytics/compare');
    },
    [params, router]
  );

  const addRun = useCallback(
    (runId: string) => {
      if (params.selectedRunIds.includes(runId)) return;
      updateParams({ selectedRunIds: [...params.selectedRunIds, runId] });
    },
    [params.selectedRunIds, updateParams]
  );

  const removeRun = useCallback(
    (runId: string) => {
      updateParams({ selectedRunIds: params.selectedRunIds.filter((id) => id !== runId) });
    },
    [params.selectedRunIds, updateParams]
  );

  const toggleMetric = useCallback(
    (metric: string) => {
      const metrics = params.selectedMetrics.includes(metric)
        ? params.selectedMetrics.filter((m) => m !== metric)
        : [...params.selectedMetrics, metric];
      updateParams({ selectedMetrics: metrics });
    },
    [params.selectedMetrics, updateParams]
  );

  const setAlignmentMode = useCallback(
    (mode: AlignmentMode) => {
      updateParams({ alignmentMode: mode });
    },
    [updateParams]
  );

  const setViewMode = useCallback(
    (mode: ComparisonViewMode) => {
      updateParams({ viewMode: mode });
    },
    [updateParams]
  );

  return {
    ...params,
    updateParams,
    addRun,
    removeRun,
    toggleMetric,
    setAlignmentMode,
    setViewMode,
  };
}
