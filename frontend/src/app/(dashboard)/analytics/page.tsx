import Link from 'next/link';
import { Suspense } from 'react';
import AnalyticsView from '@/features/analytics/analytics-view';

interface AnalyticsPageProps {
  searchParams: Promise<{ file?: string }>;
}

export default async function AnalyticsPage({ searchParams }: AnalyticsPageProps) {
  // `?file=` used to render a file-scoped analysis here. #472 moved analysis onto the run it
  // belongs to; the parameter is still read so an old link says where analysis went instead
  // of silently showing workspace totals.
  const { file: fileId } = await searchParams;

  return (
    <Suspense
      fallback={
        <div className="container mx-auto p-6">
          <div className="animate-pulse">
            <div className="h-8 bg-muted rounded w-1/3 mb-4" />
            <div className="h-4 bg-muted rounded w-2/3 mb-8" />
            <div className="h-64 bg-muted rounded mb-6" />
          </div>
        </div>
      }
    >
      {fileId && (
        <div className="container mx-auto px-6 pt-6" data-testid="file-analysis-retired-notice">
          <p className="rounded-md border border-dashed p-4 text-sm text-muted-foreground">
            Analysis now lives on the run page.{' '}
            <Link href="/runs" className="text-primary underline underline-offset-4">
              Open a run
            </Link>{' '}
            and use its Analysis tab.
          </p>
        </div>
      )}
      <AnalyticsView />
    </Suspense>
  );
}
