import { screen, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { DAY_FIRST, semicolon } from './layout-review-fixtures';
import { openReview, serveInspection, stubReviewApi } from './layout-review-harness';

it('names the sample and well columns omitted from timeseries readings', async () => {
  const api = stubReviewApi();
  const excluded = { role: 'unread', reason: 'text' };
  serveInspection(api, {
    ...semicolon,
    proposal: {
      evidence: {},
      questions: [],
      fields: {
        ...semicolon.proposal.fields,
        'header.find': ['Timestamp', 'pH', 'Sample ID', 'Well'],
        'columns.0': DAY_FIRST,
        'columns.2': excluded,
        'columns.3': excluded,
      },
    },
  });
  openReview('Plate.csv');
  const omissions = within(await screen.findByRole('region', { name: 'Left out of readings' }));
  expect(omissions.getByText(/Column 3 · Sample ID · text or identifier/)).toBeVisible();
  expect(omissions.getByText(/Column 4 · Well · text or identifier/)).toBeVisible();
});
