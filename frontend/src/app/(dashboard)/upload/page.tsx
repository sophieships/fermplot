import { Suspense } from 'react';
import UploadView from '@/features/upload/upload-view';
import UploadViewSkeleton from '@/features/upload/upload-view-skeleton';

export default function UploadPage() {
  return (
    <Suspense fallback={<UploadViewSkeleton />}>
      <UploadView />
    </Suspense>
  );
}
