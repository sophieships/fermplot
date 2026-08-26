'use client';

import { useEffect, useState } from 'react';
import { clearMetricColumnWidthCache } from '../lib/metric-column-width';

/**
 * When the metric column widths may be measured off a canvas, as a generation count.
 *
 * 0 on the server and through hydration, so both sides size the columns by the same
 * character arithmetic and the `<col>` widths the page was served at are the ones it
 * hydrates with. It becomes 1 once `document.fonts` reports the page's faces loaded, and
 * climbs again after each later `loadingdone` — with the width cache emptied first, since
 * every width in it was measured against whichever face was drawing at the time, which
 * before the web font arrived was the fallback (#570). A caller keys its column model on
 * the count, so a change re-measures.
 */
export function useMeasuredColumnWidths(): number {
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
