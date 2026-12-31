import { fireEvent, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import {
  seriesListing,
  workbookInspection,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { SERIES } from '../../__tests__/upload-api';
import { openReview, serveInspection, stubReviewApi } from './layout-review-harness';

it('opens run assignments for the matching vessel sheets together', async () => {
  const api = stubReviewApi();
  serveInspection(api, {
    ...workbookInspection,
    proposal: { ...workbookInspection.proposal, questions: [] },
    sheets: [
      ...workbookInspection.sheets.map((sheet) => ({ ...sheet, hidden: false })),
      { ...workbookInspection.sheets[1], name: 'Other assay', hidden: false },
    ],
  });
  api.on('post', SERIES, seriesListing(['Vessel 1', 'Vessel 2']));
  openReview('Vessels.xlsx');
  expect(
    await screen.findByText('Left out · Other assay · Different columns or units')
  ).toBeVisible();
  fireEvent.click(await screen.findByRole('button', { name: 'Assign matching sheets to runs' }));
  expect(await screen.findByRole('combobox', { name: 'Destination of Vessel 1' })).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'Destination of Vessel 2' })).toBeVisible();
  expect(api.lastRequest('post', SERIES).body).toMatchObject({
    layout_profile: {
      blocks: { source: 'sheets', read: [{ marker: 'Vessel 1' }, { marker: 'Vessel 2' }] },
      series: null,
    },
  });
});
