import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderAt } from '@/__tests__/memory-router';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError, NetworkError, ValidationError } from '@/lib/api/errors';
import FileUpload from '../components/file-upload';

const mocks = vi.hoisted(() => ({
  ingestionGet: vi.fn(),
  ingestionRetry: vi.fn(),
  toDestination: vi.fn(),
  plain: vi.fn(),
  inferFileKind: vi.fn(),
  experimentList: vi.fn(),
  experimentGet: vi.fn(),
  units: vi.fn(),
}));

vi.mock(
  '@/lib/api',
  () =>
    ({
      apiClient: {
        get: vi.fn().mockResolvedValue({ timezone: 'UTC' }),
        post: vi.fn(),
        upload: vi.fn(),
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api')>
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({
      ingestionsAPI: { get: mocks.ingestionGet, retry: mocks.ingestionRetry },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/ingestions')>
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({
      uploadAPI: {
        limits: vi.fn(),
        toDestination: mocks.toDestination,
        plain: mocks.plain,
        inferFileKind: mocks.inferFileKind,
      },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/upload')>
);
vi.mock(
  '@/lib/api/endpoints/experiments',
  () =>
    ({
      experimentsAPI: { list: mocks.experimentList, get: mocks.experimentGet },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiments')>
);
vi.mock(
  '@/lib/api/endpoints/experiment-design',
  () =>
    ({
      experimentDesignAPI: { units: mocks.units },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/experiment-design')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

import type { ApiModuleMock } from '@/__tests__/api-module-mock';

import {
  access,
  boundUnitId,
  chooseUnitDestination,
  experiment,
  experimentId,
  job,
  jobId,
  receipt,
  runId,
  selectFile,
  studyServer,
  unit,
  unitId,
} from './destination-fixtures';

const serveStudy = studyServer(mocks);

async function renderUpload(ui: ReactElement) {
  const client = createTestQueryClient();
  const view = await renderAt('/', ui, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
  return { ...view, client };
}

function lastUploadCall() {
  const call = mocks.toDestination.mock.lastCall;
  if (!call) throw new Error('no destination upload was sent');
  return { formData: call[0] as FormData, key: call[1] as string, etag: call[2] as string };
}

beforeEach(() => {
  vi.clearAllMocks();
  serveStudy(experiment(), [unit(unitId), unit(boundUnitId, { current_run_id: runId })]);
  mocks.toDestination.mockResolvedValue(receipt());
  mocks.inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  mocks.ingestionGet.mockResolvedValue(job('pending'));
});

afterEach(() => {
  vi.useRealTimers();
});

describe('Upload into a planned unit', () => {
  it('shows the study and unit context', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);

    await chooseUnitDestination();

    const review = screen.getByTestId('upload-destination-review');
    expect(review).toHaveTextContent('Glucose feed screen');
    expect(review).toHaveTextContent('Reactor A');
    expect(review).toHaveTextContent('Order 1 · Treatment · Factorial · Bay 3');
    expect(screen.getByRole('radio', { name: /Reactor B/ })).toBeDisabled();
    expect(screen.getByText(/Has execution/)).toBeInTheDocument();
  });

  it('wraps a long unit note inside its fact', async () => {
    const note = 'Feed-line-swapped-after-the-second-sampling-window-'.repeat(4);
    serveStudy(experiment(), [
      unit(unitId, { note }),
      unit(boundUnitId, { current_run_id: runId }),
    ]);
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);

    await chooseUnitDestination();

    const review = screen.getByTestId('upload-destination-review');
    const label = within(review).getByText('Unit note');
    expect(label).toHaveRole('term');
    const value = label.nextElementSibling;
    expect(value).toHaveRole('definition');
    expect(value).toHaveTextContent(note);
    expect(value).toHaveClass('[overflow-wrap:anywhere]');
  });

  it('sends the closed destination with its key and exact If-Match, then reports queued', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    await selectFile();

    await act(async () => {
      fireEvent.click(await screen.findByRole('button', { name: 'Upload into planned unit' }));
    });

    const { formData, key, etag } = lastUploadCall();
    expect(formData.get('destination')).toBe(
      JSON.stringify({ experiment_id: experimentId, unit_id: unitId })
    );
    expect(formData.has('run_id')).toBe(false);
    expect(key).toMatch(/^ui-/);
    expect(etag).toBe(`"experiment:${experimentId}:3"`);
    expect(mocks.plain).not.toHaveBeenCalled();
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.getByTestId('destination-queued')).toHaveTextContent(
      'waiting to be ingested into Reactor A of Glucose feed screen'
    );
    expect(screen.queryByTestId('destination-bound')).toBeNull();
  });

  it('acknowledges the binding only from the published result and refreshes the study', async () => {
    const onDestinationBound = vi.fn();
    mocks.ingestionGet.mockResolvedValue(job('completed'));
    await renderUpload(
      <FileUpload
        scopeKey="user:workspace"
        destinationAccess={access}
        onDestinationBound={onDestinationBound}
      />
    );
    await chooseUnitDestination();
    await selectFile();
    vi.useFakeTimers();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    await act(async () => vi.advanceTimersByTimeAsync(1000));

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
    mocks.ingestionGet.mockResolvedValue(
      job('failed', {
        error_code: 'upload_destination_unavailable',
        safe_error_message:
          'The planned destination or upload authority changed. Upload again with the current destination.',
      })
    );
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    await selectFile();
    vi.useFakeTimers();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    await act(async () => vi.advanceTimersByTimeAsync(1000));

    expect(screen.getByText('Ingestion could not be completed')).toBeInTheDocument();
    expect(screen.getByTestId('destination-not-bound')).toHaveTextContent('was not bound');
    expect(screen.queryByRole('button', { name: 'Retry ingestion' })).toBeNull();
  });

  it('keeps the file on a 412 and needs an explicit review before a fresh request', async () => {
    mocks.toDestination.mockRejectedValueOnce(
      new APIError(412, 'Precondition Failed', {
        detail: { code: 'precondition_failed', current_record_revision: '5', etag: '"x"' },
      })
    );
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    await selectFile();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    const notice = screen.getByTestId('destination-precondition');
    expect(notice).toHaveTextContent('Nothing was uploaded and the planned unit is unchanged.');
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(mocks.toDestination).toHaveBeenCalledTimes(1);
    const first = lastUploadCall();

    serveStudy(
      experiment({ name: 'Glucose feed screen v2', record_revision: '5', context_revision: '5' }),
      [unit(unitId)]
    );
    await act(async () => {
      fireEvent.click(within(notice).getByRole('button', { name: 'Load latest context' }));
    });
    await waitFor(() =>
      expect(screen.getByTestId('upload-destination-review')).toHaveTextContent(
        'Glucose feed screen v2'
      )
    );
    mocks.toDestination.mockResolvedValueOnce(receipt('5'));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    const second = lastUploadCall();
    expect(second.etag).toBe(`"experiment:${experimentId}:5"`);
    expect(second.key).not.toBe(first.key);
    expect(screen.getByTestId('destination-queued-revision')).toHaveTextContent('revision 5');
  });

  it.each([
    ['the connection drops', new NetworkError('connection lost'), 'connection dropped'],
    [
      'the 202 cannot be decoded',
      new ValidationError('Response validation failed', null),
      'could not be read',
    ],
  ])(
    'keeps the exact request when %s and only allows its identical replay',
    async (_case, error, wording) => {
      mocks.toDestination.mockRejectedValueOnce(error);
      await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
      await chooseUnitDestination();
      await selectFile();
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
      });

      const notice = screen.getByTestId('destination-uncertain');
      expect(notice).toHaveTextContent(wording);
      expect(within(notice).queryByRole('button', { name: /Discard/ })).toBeNull();
      expect(within(notice).getByRole('link', { name: 'Check Recent uploads' })).toHaveAttribute(
        'href',
        '#recent-uploads'
      );
      const first = lastUploadCall();
      expect(screen.getByRole('button', { name: 'Remove data.csv' })).toBeDisabled();
      expect(screen.getByLabelText('Read file as')).toBeDisabled();
      expect(screen.getByRole('radio', { name: /Reactor A/ })).toBeDisabled();
      expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeDisabled();
      expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();

      await act(async () => {
        fireEvent.click(within(notice).getByRole('button', { name: 'Retry the same upload' }));
      });

      const second = lastUploadCall();
      expect(second.key).toBe(first.key);
      expect(second.etag).toBe(first.etag);
      expect(second.formData.get('file')).toBe(first.formData.get('file'));
      expect(second.formData.get('destination')).toBe(first.formData.get('destination'));
      expect(screen.getByText('Upload queued')).toBeInTheDocument();
      expect(screen.getByText(/data\.csv is safely stored/)).toBeInTheDocument();
    }
  );

  it('sends once while an upload is in flight and starts fresh after a scope change discards it', async () => {
    mocks.toDestination.mockImplementationOnce(() => new Promise(() => undefined));
    const view = await renderUpload(
      <FileUpload scopeKey="user:workspace" destinationAccess={access} />
    );
    await chooseUnitDestination();
    await selectFile();
    const upload = screen.getByRole('button', { name: 'Upload into planned unit' });
    await act(async () => {
      fireEvent.click(upload);
      fireEvent.click(upload);
    });
    expect(mocks.toDestination).toHaveBeenCalledTimes(1);
    const first = lastUploadCall();

    view.rerender(<FileUpload scopeKey="user:other" destinationAccess={access} />);
    await act(async () => {});
    await chooseUnitDestination();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    expect(mocks.toDestination).toHaveBeenCalledTimes(2);
    expect(lastUploadCall().key).not.toBe(first.key);
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
  });

  it('explains a decided rejection and lets a fresh request follow', async () => {
    mocks.toDestination.mockRejectedValueOnce(
      new APIError(409, 'Conflict', { detail: { code: 'unit_bound' } })
    );
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    await selectFile();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    expect(screen.getByTestId('destination-rejected')).toHaveTextContent(
      'already has an execution'
    );
    expect(screen.getByRole('button', { name: 'Remove data.csv' })).toBeEnabled();
  });

  it('clears the destination but keeps the file when the workspace hides the study', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    await selectFile();
    mocks.toDestination.mockRejectedValueOnce(new APIError(404, 'Not Found'));

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload into planned unit' }));
    });

    expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeChecked();
    expect(screen.queryByTestId('upload-destination-review')).toBeNull();
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
  });

  it('clears the destination when the context read is refused', async () => {
    mocks.experimentGet.mockRejectedValue(new APIError(404, 'Not Found'));
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    await waitFor(() =>
      expect(screen.getByRole('radio', { name: 'A new run on its own' })).toBeChecked()
    );
    expect(screen.queryByText(/Could not load the destination/)).toBeNull();
  });

  it('keeps the destination and shows the failure when a non-API error carries a 404 status', async () => {
    mocks.experimentGet.mockRejectedValue(
      Object.assign(new Error('Proxy refused the request'), { status: 404 })
    );
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    fireEvent.click(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    );
    fireEvent.click(await screen.findByRole('radio', { name: /Glucose feed screen/ }));
    fireEvent.click(await screen.findByRole('radio', { name: /Reactor A/ }));

    expect(
      await screen.findByText('Could not load the destination: Proxy refused the request')
    ).toBeInTheDocument();
    expect(
      screen.getByRole('radio', { name: 'A new run bound to a planned unit in an experiment' })
    ).toBeChecked();
    expect(screen.getByRole('radio', { name: /Reactor A/ })).toBeChecked();
  });

  it('holds the selection through a transient capability check and drops it on withdrawal', async () => {
    const view = await renderUpload(
      <FileUpload scopeKey="user:workspace" destinationAccess={access} />
    );
    await chooseUnitDestination();
    await selectFile();

    view.rerender(
      <FileUpload
        scopeKey="user:workspace"
        destinationAccess={{
          retained: true,
          verified: false,
          reason: 'Checking write availability…',
        }}
      />
    );

    expect(screen.getByTestId('upload-destination-review')).toBeInTheDocument();
    expect(screen.getByText('Checking write availability…')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();

    view.rerender(
      <FileUpload
        scopeKey="user:workspace"
        destinationAccess={{
          retained: false,
          verified: false,
          reason: 'Planning changes are unavailable in this workspace.',
        }}
      />
    );

    expect(screen.queryByTestId('upload-destination')).toBeNull();
    expect(screen.getByText('data.csv')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
  });

  it('starts from a study link with the unit preselected and its context loaded', async () => {
    await renderUpload(
      <FileUpload
        scopeKey="user:workspace"
        destinationAccess={access}
        initialDestination={{ experimentId, unitId }}
      />
    );

    expect(await screen.findByTestId('upload-destination-review')).toHaveTextContent('Reactor A');
    expect(mocks.units).toHaveBeenCalledWith(
      experimentId,
      expect.objectContaining({ unit_ids: [unitId], include_retired: true }),
      expect.anything()
    );
  });

  it('blocks the upload when the reviewed unit is no longer empty', async () => {
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await chooseUnitDestination();
    serveStudy(experiment(), [unit(unitId, { current_run_id: runId })]);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Refresh context' }));
    });
    await selectFile();

    expect(
      await screen.findByText('This planned unit already has an execution. Choose an empty unit.')
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload into planned unit' })).toBeDisabled();
    expect(mocks.toDestination).not.toHaveBeenCalled();
  });

  it('leaves the ordinary upload untouched when no destination is chosen', async () => {
    mocks.plain.mockResolvedValue({
      file_id: null,
      data_source_id: '99999999-1111-4222-8333-444444444444',
      run_id: runId,
      filename: 'data.csv',
      status: 'pending',
      job_id: jobId,
      is_duplicate: false,
      interpretation: {
        kind: 'timeseries',
        timezone: 'UTC',
        timestamp_policy: 'strict_iso8601_v1',
        parser_version: 'fermplot_csv_v3',
        fingerprint: 'a'.repeat(64),
      },
    });
    await renderUpload(<FileUpload scopeKey="user:workspace" destinationAccess={access} />);
    await selectFile();
    await act(async () => {});

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
    });

    const formData = mocks.plain.mock.calls[0][0] as FormData;
    expect(formData.has('destination')).toBe(false);
    expect(mocks.toDestination).not.toHaveBeenCalled();
    expect(screen.getByText('Upload queued')).toBeInTheDocument();
    expect(screen.queryByTestId('destination-queued')).toBeNull();
  });
});
