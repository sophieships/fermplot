'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { useCallback, useMemo } from 'react';

export type AlignmentMode = 'absolute' | 'relative';
export type ComparisonViewMode = 'overlay' | 'grid';
export type CompatibilityMode = 'warn' | 'strict';

export interface ComparisonContext {
  eventAnchor: string;
  phaseFilter: string;
  requestedUnit: string;
}

export interface ComparisonParams extends ComparisonContext {
  selectedRunIds: string[];
  selectedMetrics: string[];
  alignmentMode: AlignmentMode;
  viewMode: ComparisonViewMode;
  compatibilityMode: CompatibilityMode;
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

function parseCompatibilityMode(value: string | null): CompatibilityMode {
  return value === 'strict' ? 'strict' : 'warn';
}

function parseText(value: string | null): string {
  return value?.trim() ?? '';
}

function serializeParams(params: ComparisonParams): URLSearchParams {
  const search = new URLSearchParams();
  if (params.selectedRunIds.length > 0) search.set('runs', params.selectedRunIds.join(','));
  if (params.selectedMetrics.length > 0) search.set('metrics', params.selectedMetrics.join(','));
  if (params.alignmentMode !== 'absolute') search.set('align', params.alignmentMode);
  if (params.viewMode !== 'overlay') search.set('view', params.viewMode);
  // Everything below used to be component state only, so a reload or a shared
  // link silently dropped it and the reader saw a different comparison.
  if (params.compatibilityMode !== 'warn') search.set('mode', params.compatibilityMode);
  if (params.eventAnchor) search.set('anchor', params.eventAnchor);
  if (params.phaseFilter) search.set('phase', params.phaseFilter);
  if (params.requestedUnit) search.set('unit', params.requestedUnit);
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
      compatibilityMode: parseCompatibilityMode(searchParams.get('mode')),
      eventAnchor: parseText(searchParams.get('anchor')),
      phaseFilter: parseText(searchParams.get('phase')),
      requestedUnit: parseText(searchParams.get('unit')),
    }),
    [searchParams]
  );

  const updateParams = useCallback(
    (updates: Partial<ComparisonParams>) => {
      const merged = { ...params, ...updates };
      // Normalize: deduplicate and remove empty strings
      merged.selectedRunIds = [...new Set(merged.selectedRunIds.filter(Boolean))];
      merged.selectedMetrics = [...new Set(merged.selectedMetrics.filter(Boolean))];
      merged.eventAnchor = merged.eventAnchor.trim();
      merged.phaseFilter = merged.phaseFilter.trim();
      merged.requestedUnit = merged.requestedUnit.trim();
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

  const setCompatibilityMode = useCallback(
    (mode: CompatibilityMode) => {
      updateParams({ compatibilityMode: mode });
    },
    [updateParams]
  );

  const setContext = useCallback(
    (context: ComparisonContext) => {
      updateParams(context);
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
    setCompatibilityMode,
    setContext,
  };
}
