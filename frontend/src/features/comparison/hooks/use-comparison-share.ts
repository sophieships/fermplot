import { useCallback, useMemo, useState } from 'react';
import type { RunComparisonResponse } from '@/lib/api/endpoints/runs';
import { logError } from '@/lib/error-utils';
import { toast } from '@/lib/toast';
import { comparisonShareUrl, comparisonSnapshot } from '../lib/comparison-provenance';

export function useComparisonShare(comparison: RunComparisonResponse | null) {
  const [shareError, setShareError] = useState<string | null>(null);
  const provenance = useMemo(
    () => (comparison ? comparisonSnapshot(comparison) : undefined),
    [comparison]
  );
  const share = useCallback(() => {
    if (!comparison) return;
    (async () => {
      await navigator.clipboard.writeText(comparisonShareUrl(window.location.href, comparison));
      setShareError(null);
      toast.success('Comparison link copied');
    })().catch((error: unknown) => {
      logError(error);
      setShareError('The comparison link could not be copied. Try again.');
    });
  }, [comparison]);

  return { provenance, share, shareError };
}
