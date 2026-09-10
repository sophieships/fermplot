'use client';

import { useCallback, useEffect, useState } from 'react';

export interface ReviewedRevision {
  /** The revision a command may name: the one the reader has actually read. */
  etag: string | null;
  /** The server has moved past the reviewed revision. */
  diverged: boolean;
  /** Release the freeze so the next revision read from the server is adopted. */
  review: () => void;
}

/**
 * Freeze the revision a command commits against. Artifact reads are never cached, so the
 * live `If-Match` can move between the render the reader acted on and the click, which
 * would commit a version against a definition nobody read.
 */
export function useReviewedRevision(live: string | null): ReviewedRevision {
  const [reviewed, setReviewed] = useState<string | null>(null);
  useEffect(() => {
    if (reviewed === null && live !== null) setReviewed(live);
  }, [live, reviewed]);
  return {
    etag: reviewed,
    diverged: reviewed !== null && live !== null && live !== reviewed,
    review: useCallback(() => setReviewed(null), []),
  };
}
