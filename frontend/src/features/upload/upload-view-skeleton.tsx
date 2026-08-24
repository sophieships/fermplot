import { PageContainer } from '@/components/page-container';
import { Skeleton } from '@/components/ui/skeleton';

/** Mirrors UploadView's heading, form and recent-uploads columns so nothing jumps. */
export default function UploadViewSkeleton() {
  return (
    <PageContainer className="space-y-6">
      <div className="space-y-2">
        <Skeleton className="h-8 w-40" />
        <Skeleton className="h-4 w-96 max-w-full" />
      </div>
      <div className="grid gap-6 lg:grid-cols-[minmax(0,36rem)_minmax(0,1fr)] lg:items-start">
        <Skeleton className="h-56 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    </PageContainer>
  );
}
