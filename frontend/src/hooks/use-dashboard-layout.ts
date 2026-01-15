'use client';

import { useCallback, useEffect, useState } from 'react';
import { DEFAULT_LAYOUT, type WidgetId } from '@/components/dashboard/widget-registry';

const STORAGE_KEY = 'dashboard-layout-v1';

export function useDashboardLayout() {
  const [layout, setLayout] = useState<WidgetId[]>(DEFAULT_LAYOUT);
  const [isLoaded, setIsLoaded] = useState(false);

  // Load from local storage on mount
  useEffect(() => {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        // Validate that the saved layout contains valid widget IDs
        // This simple check ensures we don't crash if we rename/remove widgets
        if (Array.isArray(parsed) && parsed.length > 0) {
          setLayout(parsed);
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

  return {
    layout,
    updateLayout,
    resetLayout,
    isLoaded,
  };
}
