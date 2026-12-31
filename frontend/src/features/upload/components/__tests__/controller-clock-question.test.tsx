import { fireEvent, screen, waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';
import { inTurn } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { REVISION_ID } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import { createdProfiles, PREVIEW, previewed } from '../../__tests__/upload-api';
import { chooseDayFirst, readings, STAGED, semicolon } from './layout-review-fixtures';
import {
  approveButton,
  onLeaveOut,
  onUpload,
  openReview,
  serveInspection,
  stubReviewApi,
} from './layout-review-harness';

const run = runListItemFixture({ name: 'Vessel 4', run_end_ts_utc: '2026-11-01T12:59:10Z' });

async function reviewReset(previous: string | null = null) {
  const api = stubReviewApi();
  serveInspection(api, semicolon);
  api.on('get', '/api/runs', { runs: [run], total: 1, limit: 200, offset: 0 });
  api.on(
    'post',
    PREVIEW,
    inTurn(
      {
        ...readings,
        series: [],
        accounting: null,
        refusal: {
          code: 'clock_review_required',
          message: 'Check the clock.',
          context: {
            column: 0,
            row: previous ? 5 : 4,
            previous,
            recorded_at: '2000-01-01T00:00:10Z',
            uploaded_at: '2026-11-02T12:00:00Z',
            instrument_date: '2000-01-01',
          },
        },
      },
      readings
    )
  );
  openReview();
  await chooseDayFirst();
  await screen.findByText(/instrument clock was probably reset/);
  return api;
}

it('leaves the start blank, shows the selected run’s last reading and approves the reviewed shift', async () => {
  const api = await reviewReset();
  expect(
    screen.getByText(
      'This file starts on 1 January 2000. The instrument clock was probably reset. When did it start?'
    )
  ).toBeVisible();
  expect(approveButton()).toBeDisabled();
  await screen.findByRole('option', { name: 'Vessel 4' });
  fireEvent.change(screen.getByLabelText('Add to run'), { target: { value: run.id } });
  expect(screen.getByText('Last reading at 1 Nov 2026, 12:59:10 UTC')).toBeVisible();
  const input = screen.getByLabelText('Actual start (UTC)');
  expect(input).toHaveValue('');
  const use = screen.getByRole('button', { name: 'Use this start' });
  expect(use).toBeDisabled();
  fireEvent.change(input, { target: { value: '2026-11-01T13:00:00' } });
  fireEvent.click(use);
  await waitFor(() => expect(approveButton()).toBeEnabled());
  fireEvent.click(approveButton());
  await waitFor(() =>
    expect(onUpload).toHaveBeenCalledWith(STAGED, REVISION_ID, 'timeseries', run.id)
  );
  expect(createdProfiles(api)[0].layout.clock_review).toEqual({
    sha256: readings.sha256,
    row: 4,
    column: 0,
    recorded_at: '2000-01-01T00:00:10Z',
    uploaded_at: '2026-11-02T12:00:00Z',
    start_at: '2026-11-01T13:00:00.000Z',
  });
});

it('confirms recorded dates without supplying a start', async () => {
  const api = await reviewReset();
  fireEvent.click(screen.getByRole('button', { name: 'The dates are right' }));
  await waitFor(() => expect(approveButton()).toBeEnabled());
  expect(previewed(api)[1].layout_profile.clock_review).toMatchObject({ row: 4, start_at: null });
});

it('identifies the affected part and allows leaving the file out before approval', async () => {
  const api = await reviewReset('2026-11-01T13:00:00Z');
  expect(screen.getByText(/Row 5 starts on 1 January 2000/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Leave this file out' }));
  expect(onLeaveOut).toHaveBeenCalledOnce();
  expect(createdProfiles(api)).toHaveLength(0);
  expect(onUpload).not.toHaveBeenCalled();
});
