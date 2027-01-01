import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { expect, it } from 'vitest';
import { previewAccounting } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { createdProfiles, PREVIEW } from '../../__tests__/upload-api';
import { DAY_FIRST, readings, semicolon } from './layout-review-fixtures';
import { approveButton, openReview, serveInspection, stubReviewApi } from './layout-review-harness';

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

it('lists quality decisions next to the affected rows', async () => {
  const api = stubReviewApi();
  serveInspection(api, {
    ...semicolon,
    proposal: {
      evidence: {},
      questions: [],
      fields: {
        ...semicolon.proposal.fields,
        'columns.0': DAY_FIRST,
        'quality.pairs': [[1, 2]],
        'header.find': ['Time', 'pH', 'Quality'],
        'columns.2': { role: 'unread', reason: 'other' },
      },
    },
  });
  api.on('post', PREVIEW, {
    ...readings,
    accounting: previewAccounting({
      first_column: 0,
      omissions: [
        {
          code: 'source_excluded',
          reason: 'marked bad by the instrument',
          sheet: null,
          count: 1,
          items: [{ row: 3, cell: 'R3C2', channel: 'pH', text: '4', time_text: '1' }],
        },
      ],
      source_marks: [{ column: 1, reason: 'questionable', count: 2, rows: [5, 8] }],
    }),
  });
  openReview('Historian.csv');
  expect(await screen.findByText(/1 · marked bad by the instrument/)).toBeVisible();
  expect(
    screen.getByText('Column 2 · 2 kept and flagged as questionable · rows 5, 8')
  ).toBeVisible();
  expect(screen.queryByText(/Quality · excluded by layout/)).not.toBeInTheDocument();
});

it('shows omitted constants and saves an optional identifier without requiring an answer', async () => {
  const api = stubReviewApi();
  const header = ['Timestamp', 'pH', 'Status'];
  const unread = { role: 'unread', reason: 'text' };
  serveInspection(api, {
    ...semicolon,
    sample: [{ row: 3, cells: header }],
    proposal: {
      evidence: {},
      fields: {
        ...semicolon.proposal.fields,
        'header.find': header,
        'columns.0': DAY_FIRST,
        'columns.2': unread,
      },
      questions: [],
      defaults: [
        {
          id: 'columns.2',
          kind: 'identifier',
          columns: [2],
          per_column: false,
          evidence: [{ row: 4, column: 2, text: 'released' }],
          options: [
            {
              id: 'unread',
              label: 'Not imported',
              sets: { 'columns.2': unread },
              table: null,
              explains: null,
            },
            {
              id: 'identifier',
              label: 'Identifier',
              sets: { 'columns.2': { role: 'identifier' } },
              table: null,
              explains: null,
            },
          ],
        },
      ],
    },
  });
  openReview();
  const choice = await screen.findByRole('combobox', { name: 'Status: released' });
  expect(choice).toHaveDisplayValue('Not imported');
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.change(choice, { target: { value: 'identifier' } });
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  await waitFor(() =>
    expect(createdProfiles(api)[0].layout.columns).toEqual([
      DAY_FIRST,
      { role: 'value', time_column: 0 },
      { role: 'identifier' },
    ])
  );
});
