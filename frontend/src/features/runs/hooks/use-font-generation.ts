'use client';

import { useEffect, useState } from 'react';
import { clearMetricColumnWidthCache } from '../lib/metric-column-width';

/**
 * How many times the page's fonts have finished loading, for keying measurements on.
 *
 * 0 until `document.fonts.ready` first resolves, then climbing with every later
 * `loadingdone`. A canvas measures whichever face is drawing at the time, so a header
 * width read before the web font arrived is the fallback face's — and `metricColumnWidth`
 * caches what it measures. Each step here empties that cache first, and a column model
 * keyed on the count rebuilds against the faces now on screen. Nothing is measured while
 * the count is 0; the character arithmetic the server uses answers instead.
 */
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
