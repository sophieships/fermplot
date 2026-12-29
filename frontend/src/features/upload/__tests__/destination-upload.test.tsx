import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, deferredReply, inTurn, refusal } from '@/__tests__/fetch-stub';
import type { UploadDestinationAccepted } from '@/lib/api/endpoints/upload';
import { press, renderUpload, selectFiles } from '../components/__tests__/file-upload-harness';
import {
  access,
  boundUnitId,
  chooseUnitDestination,
  experiment,
  experimentId,
  job,
  receipt,
  runId,
  serveStudy,
  UNITS,
  unit,
  unitId,
} from './destination-fixtures';
import {
  dropConnection,
  JOB,
  replayKey,
  settle,
  stubUploadApi,
  UPLOAD,
  uploads,
} from './upload-api';
import { plainUploadAccepted } from './upload-fixtures';

let api: ApiFetchStub;

const poll = async () => {
  await act(async () => vi.advanceTimersByTimeAsync(1000));
  await settle();
};

function lastUpload() {
  const request = api.lastRequest('post', UPLOAD);
  return {
    body: request.body as FormData,
    key: replayKey(request),
    etag: request.headers.get('If-Match'),
  };
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  serveStudy(api, experiment(), [unit(unitId), unit(boundUnitId, { current_run_id: runId })]);
  api.on('post', UPLOAD, receipt());
  api.on('get', JOB, job('pending'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('Upload into a planned unit', () => {
  it('shows the study and unit context', async () => {
    await renderUpload({ destinationAccess: access });

    await chooseUnitDestination();

    const review = screen.getByTestId('upload-destination-review');
    expect(review).toHaveTextContent('Glucose feed screen');
    expect(review).toHaveTextContent('Reactor A');
    expect(review).toHaveTextContent('Order 1 · Treatment · Factorial · Bay 3');
    expect(screen.getByRole('radio', { name: /Reactor B/ })).toBeDisabled();
    expect(screen.getByText(/Has execution/)).toBeInTheDocument();
  });

  it('shows the full unit note in the destination review', async () => {
    const note = 'Feed-line-swapped-after-the-second-sampling-window-'.repeat(4);
    serveStudy(api, experiment(), [
      unit(unitId, { note }),
      unit(boundUnitId, { current_run_id: runId }),
    ]);
    await renderUpload({ destinationAccess: access });

    await chooseUnitDestination();

    const review = screen.getByTestId('upload-destination-review');
    const label = within(review).getByText('Unit note');
    expect(label).toHaveRole('term');
    const value = label.nextElementSibling;
    expect(value).toHaveRole('definition');
    expect(value).toHaveTextContent(note);
  });

  it('sends the closed destination with its key and exact If-Match, then reports queued', async () => {
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');

    await press('Upload into planned unit');

    const { body, key, etag } = lastUpload();
    expect(body.get('destination')).toBe(
      JSON.stringify({ experiment_id: experimentId, unit_id: unitId })
    );
    expect(body.has('run_id')).toBe(false);
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"experiment:${experimentId}:3"`);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.getByTestId('destination-queued')).toHaveTextContent(
      'waiting to be ingested into Reactor A of Glucose feed screen'
    );
    expect(screen.queryByTestId('destination-bound')).toBeNull();
  });

  it('acknowledges the binding only from the published result and refreshes the study', async () => {
    const onDestinationBound = vi.fn();
    api.on('get', JOB, job('completed'));
    await renderUpload({ destinationAccess: access, onDestinationBound });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    vi.useFakeTimers();
    await press('Upload into planned unit');

    await poll();

    const bound = screen.getByTestId('destination-bound');
    expect(bound).toHaveTextContent('data.csv is now a run in Reactor A of Glucose feed screen');
    expect(bound).toHaveTextContent('Rows Processed:3');
    expect(bound).toHaveTextContent('Columns Detected:2');
    expect(screen.queryByTestId('upload-destination-review')).toBeNull();
    expect(within(bound).getByRole('link', { name: 'View run' })).toHaveAttribute(
      'href',
      `/runs/${runId}`
    );
    expect(within(bound).getByRole('link', { name: 'Open experiment' })).toHaveAttribute(
      'href',
      `/experiments/${experimentId}`
    );
    expect(onDestinationBound).toHaveBeenCalledWith(
      expect.objectContaining({ unit_id: unitId, record_revision: '4' })
    );
  });

  it('says the unit stayed empty when the worker refuses the destination', async () => {
    api.on(
      'get',
      JOB,
      job('failed', {
        error_code: 'upload_destination_unavailable',
        safe_error_message:
          'The planned destination or upload authority changed. Upload again with the current destination.',
      })
    );
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    vi.useFakeTimers();
    await press('Upload into planned unit');

    await poll();

    expect(screen.getByText('Ingestion could not be completed')).toBeInTheDocument();
    expect(screen.getByTestId('destination-not-bound')).toHaveTextContent('was not bound');
    expect(screen.queryByRole('button', { name: 'Retry ingestion' })).toBeNull();
  });

  it('keeps the file on a 412 and needs an explicit review before a fresh request', async () => {
    api.on(
      'post',
      UPLOAD,
      refusal(412, { code: 'precondition_failed', current_record_revision: '5', etag: '"x"' })
    );
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    await press('Upload into planned unit');

    const notice = screen.getByTestId('destination-precondition');
    expect(notice).toHaveTextContent('Nothing was uploaded and the planned unit is unchanged.');
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(uploads(api)).toHaveLength(1);
    const first = lastUpload();

    serveStudy(
      api,
      experiment({ name: 'Glucose feed screen v2', record_revision: '5', context_revision: '5' }),
      [unit(unitId)]
    );
    fireEvent.click(within(notice).getByRole('button', { name: 'Load latest context' }));
    await settle();
    await waitFor(() =>
      expect(screen.getByTestId('upload-destination-review')).toHaveTextContent(
        'Glucose feed screen v2'
      )
    );
    api.on('post', UPLOAD, receipt('5'));
    await press('Upload into planned unit');

    const second = lastUpload();
    expect(second.etag).toBe(`"experiment:${experimentId}:5"`);
    expect(second.key).not.toBe(first.key);
    expect(screen.getByTestId('destination-queued-revision')).toHaveTextContent('revision 5');
  });

  it.each([
    ['the connection drops', dropConnection, 'connection dropped'],
    [
      'the 202 cannot be decoded',
      () => new Response('<html>', { headers: { 'Content-Type': 'application/json' } }),
      'could not be read',
    ],
  ])(
    'keeps the exact request when %s and only allows its identical replay',
    async (_case, failure, wording) => {
      api.on('post', UPLOAD, inTurn<UploadDestinationAccepted>(failure, receipt()));
      await renderUpload({ destinationAccess: access });
      await chooseUnitDestination();
      const [file] = await selectFiles('data.csv');
      await press('Upload into planned unit');

      const notice = screen.getByTestId('destination-uncertain');
      expect(notice).toHaveTextContent(wording);
      expect(within(notice).queryByRole('button', { name: /Discard/ })).toBeNull();
      expect(within(notice).getByRole('link', { name: 'Check Recent uploads' })).toHaveAttribute(
        'href',
        '#recent-uploads'
      );
      const first = lastUpload();
      expect(screen.getByRole('button', { name: 'Remove data.csv' })).toBeDisabled();
      expect(screen.getByLabelText('Read file as')).toBeDisabled();
      expect(screen.getByRole('radio', { name: /Reactor A/ })).toBeDisabled();
      expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeDisabled();
      expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();

      fireEvent.click(within(notice).getByRole('button', { name: 'Retry the same upload' }));
      await settle();

      const second = lastUpload();
      expect(second.key).toBe(first.key);
      expect(second.etag).toBe(first.etag);
      expect(first.body.get('file')).toBe(file);
      expect(second.body.get('file')).toBe(file);
      expect(second.body.get('destination')).toBe(first.body.get('destination'));
      expect(screen.getByText('Upload queued')).toBeInTheDocument();
      expect(screen.getByText(/data\.csv is safely stored/)).toBeInTheDocument();
    }
  );

  it('sends once while an upload is in flight and starts fresh after a scope change discards it', async () => {
    api.on('post', UPLOAD, inTurn(deferredReply<UploadDestinationAccepted>().promise, receipt()));
    const view = await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    const upload = screen.getByRole('button', { name: 'Upload into planned unit' });
    await act(async () => {
      fireEvent.click(upload);
      fireEvent.click(upload);
    });
    expect(uploads(api)).toHaveLength(1);
    const first = lastUpload();

    view.update({ scopeKey: 'user:other', destinationAccess: access });
    await settle();
    await chooseUnitDestination();
    await press('Upload into planned unit');

    expect(uploads(api)).toHaveLength(2);
    expect(lastUpload().key).not.toBe(first.key);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
  });

  it('explains a decided rejection and lets a fresh request follow', async () => {
    api.on('post', UPLOAD, refusal(409, { code: 'unit_bound' }));
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    await press('Upload into planned unit');

    expect(screen.getByTestId('destination-rejected')).toHaveTextContent(
      'already has an execution'
    );
    expect(screen.getByRole('button', { name: 'Remove data.csv' })).toBeEnabled();
  });

  it('clears the destination but keeps the file when the workspace hides the study', async () => {
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');
    api.on('post', UPLOAD, refusal(404, 'Not Found'));

    await press('Upload into planned unit');

    expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeChecked();
    expect(screen.queryByTestId('upload-destination-review')).toBeNull();
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
  });

  it('holds the selection through a transient capability check and drops it on withdrawal', async () => {
    const view = await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    await selectFiles('data.csv');

    view.update({
      destinationAccess: {
        retained: true,
        verified: false,
        reason: 'Checking write availability…',
      },
    });

    expect(screen.getByTestId('upload-destination-review')).toBeInTheDocument();
    expect(screen.getByText('Checking write availability…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();

    view.update({
      destinationAccess: {
        retained: false,
        verified: false,
        reason: 'Planning changes are unavailable in this workspace.',
      },
    });

    expect(screen.queryByTestId('upload-destination')).toBeNull();
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
  });

  it('starts from a study link with the unit preselected and its context loaded', async () => {
    await renderUpload({
      destinationAccess: access,
      initialDestination: { experimentId, unitId },
    });

    expect(await screen.findByTestId('upload-destination-review')).toHaveTextContent('Reactor A');
    const read = api.requestsTo('get', UNITS).find(({ query }) => query.has('unit_ids'));
    expect(read?.pathParams).toEqual({ experiment_id: experimentId });
    expect(read?.query.getAll('unit_ids')).toEqual([unitId]);
    expect(read?.query.get('include_retired')).toBe('true');
  });

  it('blocks the upload when the reviewed unit is no longer empty', async () => {
    await renderUpload({ destinationAccess: access });
    await chooseUnitDestination();
    serveStudy(api, experiment(), [unit(unitId, { current_run_id: runId })]);
    await press('Refresh context');
    await selectFiles('data.csv');

    expect(
      await screen.findByText('This planned unit already has an execution. Choose an empty unit.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();
    expect(uploads(api)).toEqual([]);
  });

  it('leaves the ordinary upload untouched when no destination is chosen', async () => {
    api.on('post', UPLOAD, plainUploadAccepted);
    await renderUpload({ destinationAccess: access });
    await selectFiles('data.csv');

    await press('Upload');

    expect(uploads(api)[0].has('destination')).toBe(false);
    expect(uploads(api)).toHaveLength(1);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.queryByTestId('destination-queued')).toBeNull();
  });
});
