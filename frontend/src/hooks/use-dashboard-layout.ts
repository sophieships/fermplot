'use client';

import { useCallback, useEffect, useState } from 'react';

import {
  DEFAULT_LAYOUT,
  WIDGET_REGISTRY,
  type WidgetId,
} from '@/components/dashboard/widget-registry';

// v1 layouts were stored before the ids were reconciled against the registry; they are
// dropped rather than migrated so a stale order cannot outlive the widget set it named.
const STORAGE_KEY = 'dashboard-layout-v2';

/** Keeps the stored order, drops ids the registry no longer has, appends ones it gained. */
function reconcileLayout(stored: unknown): WidgetId[] | null {
  if (!Array.isArray(stored)) return null;

  const known = stored.filter(
    (id): id is WidgetId => typeof id === 'string' && id in WIDGET_REGISTRY
  );
  const ordered = [...new Set(known)];
  ordered.push(...DEFAULT_LAYOUT.filter((id) => !ordered.includes(id)));
  return ordered;
}

export function useDashboardLayout() {
  const [layout, setLayout] = useState<WidgetId[]>(DEFAULT_LAYOUT);
  const [isLoaded, setIsLoaded] = useState(false);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {
        const reconciled = reconcileLayout(JSON.parse(saved));
        if (reconciled) {
          setLayout(reconciled);
        }
      }
    } catch (error) {
      console.error('Failed to load dashboard layout:', error);
    } finally {
      setIsLoaded(true);
    }
  }, []);

  const updateLayout = useCallback((newLayout: WidgetId[]) => {
    setLayout(newLayout);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(newLayout));
    } catch (error) {
      console.error('Failed to save dashboard layout:', error);
    }
  }, []);

  const resetLayout = useCallback(() => {
    updateLayout(DEFAULT_LAYOUT);
  }, [updateLayout]);

  return { layout, updateLayout, resetLayout, isLoaded };
}
