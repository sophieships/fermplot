import { Skeleton } from '@/components/ui/skeleton';
import { dynamic } from '@/lib/dynamic';

export const LazyLayoutReview = dynamic(
  () => import('./layout-review').then((module) => module.LayoutReview),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);

export const LazyAssayReaderMap = dynamic(
  () => import('./assay-reader-map').then((module) => module.AssayReaderMap),
  { loading: () => <Skeleton className="h-40 w-full" /> }
);
