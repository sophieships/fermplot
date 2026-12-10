import { lazy } from 'react';

export { IngestionStatus } from './components/ingestion-status';
export { CommandError } from './components/layout-review-approve';
export { plainUploadRefusal, uploadRefusal } from './hooks/use-plain-upload';
export { useProfileApproval } from './hooks/use-profile-approval';
export { fileIdentity } from './lib/upload-destination';

export const LazyLayoutReviewExtend = lazy(() =>
  import('./components/layout-review-extend').then(({ LayoutReviewExtend }) => ({
    default: LayoutReviewExtend,
  }))
);
