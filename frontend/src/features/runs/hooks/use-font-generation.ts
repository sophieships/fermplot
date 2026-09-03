'use client';

import { useEffect, useState } from 'react';
import { clearMetricColumnWidthCache } from '../lib/metric-column-width';

// 0 until `document.fonts.ready` first resolves, then +1 per `loadingdone`. Each step
// empties `metricColumnWidth`'s cache first; nothing is measured while the count is 0.
export function useFontGeneration(): number {
  const [generation, setGeneration] = useState(0);

  useEffect(() => {
    const fonts = typeof document !== 'undefined' ? document.fonts : undefined;
    if (!fonts) return;
    let active = true;
    const advance = () => {
      if (active) setGeneration((current) => current + 1);
    };
    const remeasure = () => {
      clearMetricColumnWidthCache();
      advance();
    };
    void fonts.ready.then(advance);
    fonts.addEventListener('loadingdone', remeasure);
    return () => {
      active = false;
      fonts.removeEventListener('loadingdone', remeasure);
    };
  }, []);

  return generation;
}
