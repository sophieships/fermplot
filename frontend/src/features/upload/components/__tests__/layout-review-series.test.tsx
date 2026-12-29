import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, expect, it } from 'vitest';
import { type ApiFetchStub, inTurn } from '@/__tests__/fetch-stub';
import { previewAccounting, previewOf } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import {
  NEXT_REVISION_ID,
  PREVIEW_DIGEST,
  profileMatch,
} from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type { SourceProfileMatch } from '@/lib/api/endpoints/source-files';
import type { LayoutFields } from '@/lib/validation/source-files.schema';
import {
  APPROVE,
  PREVIEW,
  previewed,
  proposedRevisions,
  serveProfileCommands,
} from '../../__tests__/upload-api';
import { overBound, STAGED, twoChannelInspection, twoChannels } from './layout-review-fixtures';
import {
  approveButton,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

const OTHER_PROFILE = '12121212-1212-4121-8121-121212121212';

let api: ApiFetchStub;

function openMatched(matches: SourceProfileMatch[], inspection = twoChannelInspection) {
  serveInspection(api, { ...inspection, matches });
  return openReview();
}

beforeEach(() => {
  api = stubReviewApi();
  api.on('post', PREVIEW, twoChannels);
  serveProfileCommands(api, { target: 'samples' });
});

const loggerLayout: LayoutFields = {
  target: 'timeseries',
  header: { find: ['Timestamp', 'pH', 'Timestamp', 'pH'] },
  columns: [
    { role: 'time' },
    { role: 'value', time_column: 0, series: 'A' },
    { role: 'time' },
    { role: 'value', time_column: 2, series: 'B' },
  ],
  series: { select: 'A' },
};

it.each(['B', 'LG-999'])('approves the selected logger beside %s', async (peer) => {
  api.on(
    'post',
    PREVIEW,
    inTurn(
      previewOf({
        accounting: previewAccounting({
          first_column: 1,
          preamble_sample: [
            { row: 1, column: 2, text: peer },
            { row: 1, column: 4, text: 'A' },
          ],
          selected_sample: [{ row: 4, column: 2, text: '7.2' }],
        }),
        preview_digest: 'e'.repeat(64),
      }),
      previewOf({
        accounting: previewAccounting({
          first_column: 1,
          selected_sample: [{ row: 4, column: 4, text: '6.2' }],
        }),
        preview_digest: PREVIEW_DIGEST,
      })
    )
  );
  openMatched([profileMatch('series_review', { layout: loggerLayout })]);
  expect(await screen.findByText(`R1C3 ${peer}`)).toBeVisible();
  expect(screen.queryByText('R4C3 7.2')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();
  const approve = approveButton();
  expect(approve).toBeDisabled();
  const first = screen.getByLabelText(/Column 3 · pH/);
  const second = screen.getByLabelText(/Column 5 · pH/);
  expect(first).toHaveValue('');
  expect(second).toHaveValue('');
  fireEvent.change(first, { target: { value: peer } });
  fireEvent.change(second, { target: { value: peer } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: 'LG-123' } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: 'A' } });
  expect(await screen.findByText('R4C5 6.2')).toBeVisible();
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(proposedRevisions(api)[0].layout.columns).toEqual([
    { role: 'time' },
    { role: 'value', time_column: 0, series: peer },
    { role: 'time' },
    { role: 'value', time_column: 2, series: 'A' },
  ]);
  expect(api.lastRequest('post', APPROVE).body).toMatchObject({ preview_digest: PREVIEW_DIGEST });
});

it('keeps a reviewable duplicate header available alongside an exact match', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time (h)', 'pH', 'pH'] },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'unread', reason: 'other' },
    ],
  };
  openMatched([
    profileMatch('exact', { profileId: OTHER_PROFILE, name: 'Another sheet' }),
    profileMatch('series_review', { layout }),
  ]);
  const choice = await screen.findByRole('radio', { name: 'Bioreactor export, revision 1' });
  expect(choice).not.toBeChecked();
  fireEvent.click(choice);
  fireEvent.click(screen.getByRole('button', { name: 'Review columns' }));
  const picker = await screen.findByRole('combobox', { name: 'pH' });
  const approve = approveButton();
  expect(approve).toBeDisabled();
  fireEvent.change(picker, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(proposedRevisions(api)[0].layout.columns).toEqual([
    { role: 'time' },
    { role: 'unread', reason: 'other' },
    { role: 'value', time_column: 0 },
  ]);
});

it('requires a fresh time column when moving a repeated value between clocks', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time (h)', 'pH', 'Time (h)', 'pH'] },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'time' },
      { role: 'unread', reason: 'other' },
    ],
  };
  api.on('post', PREVIEW, {
    ...twoChannels,
    accounting: previewAccounting({ first_column: 0 }),
  });
  openMatched([profileMatch('series_review', { layout })]);
  const value = await screen.findByRole('combobox', { name: 'pH' });
  const approve = approveButton();
  fireEvent.change(value, { target: { value: '1' } });
  const time = screen.getByRole('combobox', { name: 'Time column for pH' });
  fireEvent.change(time, { target: { value: '0' } });
  await waitFor(() => expect(approve).toBeEnabled());

  fireEvent.change(value, { target: { value: '3' } });
  expect(time).toHaveValue('');
  expect(approve).toBeDisabled();
  expect(screen.queryByRole('region', { name: 'Readings' })).not.toBeInTheDocument();
  fireEvent.change(time, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
  expect(time).toHaveDisplayValue('Column 3');
  const columns = [
    { role: 'time' },
    { role: 'unread', reason: 'other' },
    { role: 'time' },
    { role: 'value', time_column: 2 },
  ];
  expect(previewed(api).at(-1)?.layout_profile.columns).toEqual(columns);
  fireEvent.click(approve);
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'timeseries')
  );
  expect(proposedRevisions(api)[0].layout.columns).toEqual(columns);
});

it('reviews repeated headers in the selected block without moving an identifier', async () => {
  const layout: LayoutFields = {
    header: { find: ['Time', 'Temp', 'Other', 'Vessel'] },
    series: { select: 'B' },
    blocks: {
      read: [
        { marker: 'A' },
        { marker: 'Logger B', series: 'B', header: ['Time', 'pH', 'pH', 'pH'] },
      ],
    },
    columns: [
      { role: 'time' },
      { role: 'value', time_column: 0 },
      { role: 'unread', reason: 'other' },
      { role: 'identifier' },
    ],
  };
  openMatched([profileMatch('series_review', { layout })]);
  const picker = await screen.findByRole('combobox', { name: 'pH' });
  expect(
    within(picker)
      .getAllByRole('option')
      .map((option) => option.textContent)
  ).toEqual(['Choose a column', 'Table column 2', 'Table column 3']);
  const approve = approveButton();
  expect(approve).toBeDisabled();
  fireEvent.change(picker, { target: { value: '2' } });
  await waitFor(() => expect(approve).toBeEnabled());
});

it('assigns each sample metric to a distinct repeated header and preserves the unread slot', async () => {
  const layout: LayoutFields = {
    target: 'samples',
    header: { find: ['Time', 'Sample', 'Gln', 'Gln', 'Gln'] },
    columns: [
      { role: 'time' },
      { role: 'sample_code' },
      { role: 'analyte', metric: 'gln-a', unit: 'mM' },
      { role: 'analyte', metric: 'gln-b', unit: 'g/L' },
      { role: 'unread', reason: 'other' },
    ],
  };
  const match = profileMatch('series_review', { layout });
  if (match.next_revision) match.next_revision.sample_order = 'reading_after_sample';
  openMatched([match]);
  const first = await screen.findByRole('combobox', { name: 'Gln · gln-a' });
  const second = screen.getByRole('combobox', { name: 'Gln · gln-b' });
  const approve = approveButton();
  fireEvent.change(first, { target: { value: '3' } });
  expect(approve).toBeDisabled();
  fireEvent.change(second, { target: { value: '3' } });
  expect(approve).toBeDisabled();
  expect(approve).toHaveAccessibleDescription('Choose a different column for each measurement.');
  fireEvent.change(second, { target: { value: '4' } });
  await waitFor(() => expect(approve).toBeEnabled());
  fireEvent.click(approve);
  await waitFor(() => expect(onUpload).toHaveBeenCalledWith(STAGED, NEXT_REVISION_ID, 'assay'));
  expect(proposedRevisions(api)[0].sample_order).toBe('reading_after_sample');
  expect(proposedRevisions(api)[0].layout.columns).toEqual([
    { role: 'time' },
    { role: 'sample_code' },
    { role: 'unread', reason: 'other' },
    { role: 'analyte', metric: 'gln-a', unit: 'mM' },
    { role: 'analyte', metric: 'gln-b', unit: 'g/L' },
  ]);
});

it('does not offer an upload when series review exceeds the preview limit', async () => {
  api.on('post', PREVIEW, inTurn(overBound, twoChannels));
  openMatched([profileMatch('series_review', { layout: loggerLayout })]);
  await screen.findByRole('alert');
  expect(approveButton()).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument();
});
