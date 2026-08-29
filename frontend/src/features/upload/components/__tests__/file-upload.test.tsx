import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FileUploadResponseSchema } from '@/lib/validation/file-upload.schema';
import FileUpload from '../file-upload';

const navigationMocks = vi.hoisted(() => ({ push: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: navigationMocks.push }),
}));

vi.mock('@/lib/api', () => ({
  apiClient: {
    get: vi.fn(),
    upload: vi.fn(),
  },
}));

import { apiClient } from '@/lib/api';

const uploadResponse = {
  file_id: 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa',
  data_source_id: 'cccccccc-cccc-cccc-cccc-cccccccccccc',
  run_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
  data_revision: '1',
  filename: 'data.csv',
  status: 'processed',
  rows_processed: 3,
  columns_detected: ['a', 'b'],
  time_ranges: {},
};

function selectFile() {
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  const file = new File(['a,b\n1,2'], 'data.csv', { type: 'text/csv' });
  fireEvent.change(input, { target: { files: [file] } });
}

describe('FileUpload file-kind selector', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.get).mockResolvedValue({ timezone: 'UTC' });
    vi.mocked(apiClient.upload).mockResolvedValue(uploadResponse);
  });

  it('defaults file_kind to timeseries', async () => {
    render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));

    await waitFor(() => expect(apiClient.upload).toHaveBeenCalledTimes(1));
    const formData = vi.mocked(apiClient.upload).mock.calls[0][1] as FormData;
    expect(formData.get('file_kind')).toBe('timeseries');
  });

  it('appends the chosen file_kind to the upload form data', async () => {
    render(<FileUpload />);
    selectFile();

    await userEvent.selectOptions(await screen.findByLabelText('File Kind'), 'assay');
    await userEvent.click(screen.getByRole('button', { name: 'Upload' }));

    await waitFor(() => expect(apiClient.upload).toHaveBeenCalledTimes(1));
    const formData = vi.mocked(apiClient.upload).mock.calls[0][1] as FormData;
    expect(formData.get('file_kind')).toBe('assay');
  });
});

describe('FileUpload default timezone failure', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.get).mockRejectedValue(new Error('settings unavailable'));
    vi.mocked(apiClient.upload).mockResolvedValue(uploadResponse);
  });

  it('requires an explicit timezone choice instead of silently uploading as UTC', async () => {
    render(<FileUpload />);
    selectFile();

    expect(
      await screen.findByText(/workspace default timezone could not be loaded/i)
    ).toBeInTheDocument();
    const uploadButton = screen.getByRole('button', { name: 'Upload' });
    expect(uploadButton).toBeDisabled();
    expect(apiClient.upload).not.toHaveBeenCalled();

    await userEvent.selectOptions(screen.getByLabelText('Data Timezone'), 'UTC');
    expect(uploadButton).toBeEnabled();
    await userEvent.click(uploadButton);

    await waitFor(() => expect(apiClient.upload).toHaveBeenCalledTimes(1));
    const formData = vi.mocked(apiClient.upload).mock.calls[0][1] as FormData;
    expect(formData.get('timezone')).toBe('UTC');
  });
});

describe('FileUpload success routing', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(apiClient.get).mockResolvedValue({ timezone: 'UTC' });
    vi.mocked(apiClient.upload).mockResolvedValue(uploadResponse);
  });

  it('offers the created run as a link once the upload succeeds', async () => {
    render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));

    const link = await screen.findByRole('link', { name: 'View run' });
    expect(link).toHaveAttribute('href', `/runs/${uploadResponse.run_id}`);
  });

  it('redirects to the created run rather than the analytics file view', async () => {
    render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));

    // The component leaves the summary on screen for 2s before navigating, so the
    // wait has to outlast that; raise it here if the delay in the component grows.
    await waitFor(
      () => expect(navigationMocks.push).toHaveBeenCalledWith(`/runs/${uploadResponse.run_id}`),
      { timeout: 4000 }
    );
    expect(navigationMocks.push).not.toHaveBeenCalledWith(expect.stringContaining('/analytics'));
  }, 10000);

  it('proceeds to the run when the backend short-circuits a duplicate upload', async () => {
    // The duplicate short-circuit answers 200 with file_id: null (#490). Feed the response
    // through the real client schema so a schema that rejects it fails here, not only in
    // production.
    const duplicateResponse = FileUploadResponseSchema.parse({
      ...uploadResponse,
      file_id: null,
      job_id: null,
      is_duplicate: true,
      rows_processed: 0,
      columns_detected: [],
      time_ranges: {},
    });
    vi.mocked(apiClient.upload).mockResolvedValue(duplicateResponse);

    render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));

    const link = await screen.findByRole('link', { name: 'View run' });
    expect(link).toHaveAttribute('href', `/runs/${uploadResponse.run_id}`);
    expect(screen.getByText('Duplicate upload recognized')).toBeInTheDocument();
    expect(
      screen.getByText(
        `${uploadResponse.filename} was recognized as a duplicate of existing data in run ${uploadResponse.run_id}. No new rows were added.`
      )
    ).toBeInTheDocument();
    expect(screen.queryByText('Rows Processed:')).not.toBeInTheDocument();
    expect(screen.queryByText('Time Ranges:')).not.toBeInTheDocument();
    await waitFor(
      () => expect(navigationMocks.push).toHaveBeenCalledWith(`/runs/${uploadResponse.run_id}`),
      { timeout: 4000 }
    );
  }, 10000);

  it('keeps the summary readable when a time range is not a pair', async () => {
    // Widening time_ranges to `list[float]` made this reachable: the old tuple schema
    // guaranteed range[1], and indexing blind would throw mid-render on a short list.
    vi.mocked(apiClient.upload).mockResolvedValue(
      FileUploadResponseSchema.parse({ ...uploadResponse, time_ranges: { 'OD 600': [0] } })
    );

    render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));

    expect(await screen.findByText('unavailable')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'View run' })).toBeInTheDocument();
  });

  it('drops a pending redirect when the upload form unmounts', async () => {
    const { unmount } = render(<FileUpload />);
    selectFile();

    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));
    await screen.findByRole('link', { name: 'View run' });
    unmount();

    // Outlast the component's own redirect delay: the point is that nothing fires.
    await new Promise((resolve) => setTimeout(resolve, 2500));
    expect(navigationMocks.push).not.toHaveBeenCalled();
  }, 10000);

  it("keeps a failed second upload's error on screen instead of redirecting to the first run", async () => {
    vi.mocked(apiClient.upload)
      .mockResolvedValueOnce(uploadResponse)
      .mockRejectedValueOnce(new Error('backend exploded'));

    render(<FileUpload />);
    selectFile();
    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));
    await screen.findByRole('link', { name: 'View run' });

    // Start the second upload inside the first one's redirect delay.
    selectFile();
    await userEvent.click(await screen.findByRole('button', { name: 'Upload' }));
    await screen.findByText(/Failed to upload data.csv/);

    await new Promise((resolve) => setTimeout(resolve, 2500));
    expect(navigationMocks.push).not.toHaveBeenCalled();
    expect(screen.getByText(/Failed to upload data.csv/)).toBeInTheDocument();
  }, 10000);
});
