import { lazy } from 'react';

export { CommandError } from './components/layout-review-approve';
export { useExampleFile } from './hooks/use-example-file';
export { uploadRefusal } from './hooks/use-plain-upload';
export { useProfileApproval } from './hooks/use-profile-approval';

export const LazyLayoutReviewExtend = lazy(() =>
  import('./components/layout-review-extend').then(({ LayoutReviewExtend }) => ({
    default: LayoutReviewExtend,
  }))
);

export const LazyRevisionReview = lazy(() => import('./components/revision-review'));
