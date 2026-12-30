import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { press, renderUpload, selectFiles } from '../components/__tests__/file-upload-harness';
import {
  access,
  boundUnitId,
  chooseUnitDestination,
  experiment,
  job,
  pickBoundRun,
  receipt,
  runId,
  serveStudy,
  unit,
  unitId,
} from './destination-fixtures';
import { JOB, settle, stubUploadApi, UPLOAD } from './upload-api';

let api: ApiFetchStub;

async function uploadIntoUnit(): Promise<void> {
  await renderUpload({ destinationAccess: access });
  await chooseUnitDestination();
  await selectFiles('data.csv');
  vi.useFakeTimers();
  await press('Upload into planned unit');
  await act(async () => vi.advanceTimersByTimeAsync(1000));
  await settle();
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

describe('FileUpload ingestion alerts for a planned unit', () => {
  it('replaces the queued notice with the binding and its metric resolution', async () => {
    const finished = job('completed');
    if (!finished.result) throw new Error('completed job fixture has no result');
    const resolution_status = { ...finished.result.resolution_status, unresolved: ['Glucose'] };
    api.on('get', JOB, {
      ...finished,
      result: { ...finished.result, resolution_status },
    });

    await uploadIntoUnit();

    expect(screen.getByTestId('destination-bound')).toHaveTextContent('Needs mapping: Glucose');
    expect(screen.queryByText('Upload queued')).toBeNull();
    expect(screen.queryByTestId('destination-unconfirmed')).toBeNull();
  });

  it('says the binding is unconfirmed when the finished job reports none', async () => {
    const finished = job('completed');
    if (!finished.result) throw new Error('completed job fixture has no result');
    api.on('get', JOB, {
      ...finished,
      result: { ...finished.result, destination: null },
    });

    await uploadIntoUnit();

    expect(screen.getByText('Ingestion finished without a reported binding')).toBeInTheDocument();
    expect(screen.queryByTestId('destination-bound')).toBeNull();
    expect(screen.queryByText('Upload queued')).toBeNull();
  });
});

describe('Planned unit destination load errors', () => {
  it('clears the destination when the context read is refused', async () => {
    api.on('get', '/api/experiments/{experiment_id}', refusal(404, 'Not Found'));
    await renderUpload({ destinationAccess: access });
    pickBoundRun();
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeChecked()
    );
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });

  it('keeps the destination and shows the failure when the context read fails', async () => {
    api.on('get', '/api/experiments/{experiment_id}', refusal(502, 'Proxy unavailable'));
    await renderUpload({ destinationAccess: access });
    pickBoundRun();
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    expect(await screen.findByText('Proxy unavailable')).toBeInTheDocument();
    expect(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    ).toBeChecked();
    expect(screen.getByRole('radio', { name: /Reactor A/ })).toBeChecked();

    api.on('get', '/api/experiments/{experiment_id}', experiment());
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByTestId('upload-destination-review')).toBeInTheDocument();
  });
});
