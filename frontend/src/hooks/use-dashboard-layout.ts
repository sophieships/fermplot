'use client';

import { useCallback, useEffect, useState } from 'react';

import {
  DEFAULT_LAYOUT,
  WIDGET_REGISTRY,
  type WidgetId,
} from '@/components/dashboard/widget-registry';

// Bumped from v1 because the v1 loader applied whatever it read verbatim: those entries can
// name widgets that no longer exist. A new key is cheaper than proving the reconciliation
// below covers every shape v1 ever held.
const STORAGE_KEY = 'dashboard-layout-v2';

/**
 * Keeps the stored order, drops duplicates and ids the registry no longer has, then appends
 * the defaults that are missing. Returns null for anything that is not an array of ids.
 */
function reconcileLayout(stored: unknown): WidgetId[] | null {
  if (!Array.isArray(stored)) return null;

  // hasOwn, not `in`: `in` walks the prototype chain, so a stored "toString" would pass as a
  // widget id and then render as undefined above the page's error boundary.
  const known = stored.filter(
    (id): id is WidgetId => typeof id === 'string' && Object.hasOwn(WIDGET_REGISTRY, id)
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
