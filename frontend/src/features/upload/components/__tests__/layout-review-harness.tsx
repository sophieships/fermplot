import { fireEvent, render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import type { ApiFetchStub } from '@/__tests__/fetch-stub';
import { testQueryWrapper } from '@/__tests__/query-client';
import type { SourceFileInspection } from '@/lib/api/endpoints/source-files';
import { INSPECTION, inspectionReply, PREVIEW, stubUploadApi } from '../../__tests__/upload-api';
import { LayoutReview } from '../layout-review';
import { readings } from './layout-review-fixtures';

export const onUpload = vi.fn();
export const onLeaveOut = vi.fn();
export const approveButton = () => screen.getByRole('button', { name: 'Approve' });

export function stubReviewApi(): ApiFetchStub {
  onUpload.mockReset();
  onLeaveOut.mockReset();
  const api = stubUploadApi();
  api.on('post', PREVIEW, readings);
  return api;
}

export function serveInspection(api: ApiFetchStub, inspection: SourceFileInspection) {
  api.on('get', INSPECTION, inspectionReply(inspection));
}

/** Opens the review of the file the API answers an inspection for. */
export function openReview(filename = 'export.csv', lastReading?: string) {
  const file = new File(['Timestamp;pH'], filename);
  const review = (blockedReason: string | null) => (
    <LayoutReview
      file={file}
      timezone="UTC"
      lastReading={lastReading}
      busy={false}
      blockedReason={blockedReason}
      onUpload={onUpload}
      onLeaveOut={onLeaveOut}
    />
  );
  const view = render(review(null), { wrapper: testQueryWrapper() });
  fireEvent.click(screen.getByRole('button', { name: 'Review layout' }));
  return { ...view, block: (reason: string) => view.rerender(review(reason)) };
}
