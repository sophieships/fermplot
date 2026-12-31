import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { previewed } from '../../__tests__/upload-api';
import { DAY_FIRST, semicolon } from './layout-review-fixtures';
import { approveButton, openReview, serveInspection, stubReviewApi } from './layout-review-harness';

it('shows the source rows and requires confirmation before reading across', async () => {
  const api = stubReviewApi();
  serveInspection(api, {
    ...semicolon,
    sample: [
      { row: 3, cells: ['Timestamp', 'pH'] },
      { row: 2, cells: ['01.11.2026 13:00:00', '7,01'] },
      { row: 3, cells: ['02.11.2026 13:10:00', '7,05'] },
    ],
    proposal: {
      evidence: {},
      fields: { ...semicolon.proposal.fields, 'header.across': 2, 'columns.0': DAY_FIRST },
      questions: [
        {
          id: 'orientation',
          kind: 'shape',
          columns: [],
          per_column: false,
          evidence: [],
          options: [
            {
              id: 'across',
              label: 'Time across row 3',
              sets: { 'header.across': 2 },
              table: null,
              explains: null,
            },
          ],
        },
      ],
    },
  });
  openReview();
  const grid = within(await screen.findByRole('table', { name: 'Time across columns' }));
  expect(grid.getByRole('columnheader', { name: 'B' })).toBeVisible();
  expect(grid.getByRole('row', { name: '4 pH 7,01 7,05' })).toBeVisible();
  expect(approveButton()).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: 'Time across row 3' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[0].layout_profile.header).toEqual({ find: ['Timestamp', 'pH'], across: 2 });
});
