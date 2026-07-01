import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import FileUpload from '../file-upload';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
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
  run_id: 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb',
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
