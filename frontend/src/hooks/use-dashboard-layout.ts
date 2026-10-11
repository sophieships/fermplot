'use client';

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  DEFAULT_LAYOUT,
  WIDGET_REGISTRY,
  type WidgetId,
} from '@/features/dashboard/components/widget-registry';
import { readStoredJson, writeStoredJson } from '@/lib/storage';

const STORAGE_KEY = 'dashboard-layout-v2';

function reconcileLayout(stored: unknown): WidgetId[] | null {
  if (!Array.isArray(stored)) return null;

  // `hasOwn`, not `in`: `in` walks the prototype chain, so a stored "toString" would pass
  // as a widget id and render as undefined above the page's error boundary.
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
  const [isEditing, setIsEditing] = useState(false);
  const layoutOnEntry = useRef<WidgetId[] | null>(null);

  useEffect(() => {
    const reconciled = reconcileLayout(readStoredJson(STORAGE_KEY));
    if (reconciled) setLayout(reconciled);
    setIsLoaded(true);
  }, []);

  const updateLayout = useCallback((newLayout: WidgetId[]) => {
    setLayout(newLayout);
    writeStoredJson(STORAGE_KEY, newLayout);
  }, []);

  const resetLayout = useCallback(() => {
    updateLayout(DEFAULT_LAYOUT);
  }, [updateLayout]);

  const beginEditing = useCallback(() => {
    layoutOnEntry.current = layout;
    setIsEditing(true);
  }, [layout]);

  const cancelEditing = useCallback(() => {
    const entry = layoutOnEntry.current;
    layoutOnEntry.current = null;
    setIsEditing(false);
    if (entry) updateLayout(entry);
  }, [updateLayout]);

  const finishEditing = useCallback(() => {
    layoutOnEntry.current = null;
    setIsEditing(false);
  }, []);

  return {
    layout,
    updateLayout,
    resetLayout,
    isLoaded,
    isEditing,
    beginEditing,
    cancelEditing,
    finishEditing,
  };
}
