'use client';

import { useState } from 'react';
import { Alert, AlertDescription } from '@/components/ui/alert';
import { useOpenUploads } from '../hooks/use-open-uploads';
import { PlainUploadTracker } from './plain-upload-outcome';

/** Follows each upload that was still being ingested when the page loaded. */
export function OpenUploads({
  scopeKey,
  onUploadComplete,
  onStatusUnavailableChange,
}: {
  scopeKey: string;
  onUploadComplete?: (success: boolean, fileName?: string) => void;
  onStatusUnavailableChange?: (unavailable: boolean) => void;
}) {
  const open = useOpenUploads(scopeKey);
  const [message, setMessage] = useState<string | null>(null);
  return (
    <>
      {open.data?.map((upload) => (
        <PlainUploadTracker
          key={`${scopeKey}:${upload.job_id}`}
          scopeKey={scopeKey}
          upload={upload}
          onUploadComplete={onUploadComplete}
          onStatusUnavailableChange={onStatusUnavailableChange}
          setUploadMessage={setMessage}
        />
      ))}
      {message && (
        <Alert variant="error" size="sm" className="mt-4">
          <AlertDescription className="block text-center">{message}</AlertDescription>
        </Alert>
      )}
    </>
  );
}
