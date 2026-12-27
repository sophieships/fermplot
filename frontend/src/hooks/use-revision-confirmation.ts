import { useState } from 'react';

export function useRevisionConfirmation(etag: string | null) {
  const [reviewed, setReviewed] = useState<string | null>(null);
  if (reviewed !== null && reviewed !== etag) setReviewed(null);

  return {
    open: reviewed !== null && reviewed === etag,
    onOpenChange: (open: boolean) => setReviewed(open ? etag : null),
  };
}
