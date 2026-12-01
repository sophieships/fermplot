import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../file-upload';

const getTimezone = vi.hoisted(() => vi.fn());
const inferFileKind = vi.hoisted(() => vi.fn());
const limits = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn(), upload: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api')
    >
);
vi.mock(
  '@/lib/api/endpoints/ingestions',
  () =>
    ({ ingestionsAPI: { get: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/ingestions')
    >
);
vi.mock(
  '@/lib/api/endpoints/upload',
  () =>
    ({ uploadAPI: { inferFileKind, limits, plain: plainUpload } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/endpoints/upload')
    >
);
vi.mock(
  '@/lib/api/endpoints/source-files',
  () =>
    ({
      sourceFilesAPI: { stage: vi.fn(), inspect: vi.fn(), preview: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-files')>
);
vi.mock('@/providers/auth-provider', () => ({
  useCurrentUser: () => ({ scopeKey: 'user:workspace', principal: null }),
}));

async function settle(): Promise<void> {
  await act(async () => {});
}

async function choose(name: string): Promise<File> {
  const file = new File(['PK'], name);
  render(<FileUpload scopeKey="user:workspace" />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={createTestQueryClient()}>{children}</QueryClientProvider>
    ),
  });
  await settle();
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
  await settle();
  return file;
}

function confirmClock(): void {
  fireEvent.click(screen.getByRole('checkbox', { name: 'The station clock reads UTC' }));
}

function sent(): FormData {
  return plainUpload.mock.calls[0][0] as FormData;
}

beforeEach(() => {
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'Europe/Paris' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  limits.mockResolvedValue({
    accepted_extensions: ['.csv'],
    accepted_media_types: ['text/csv'],
    assay_readers: [],
    layout_profile_extensions: ['.csv', '.tsv', '.txt', '.xlsx'],
    layout_profile_max_bytes: 1024,
    layout_profile_media_types: [],
    max_file_size_bytes: 50 * 1024 * 1024,
    station_extensions: ['.zip'],
  });
  plainUpload.mockReturnValue(new Promise(() => undefined));
});

it('reads a ZIP as a station and holds the upload until its clock is confirmed', async () => {
  const file = await choose('station.zip');

  expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
    'ambr 250 station'
  );
  expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
  expect(screen.getByRole('option', { name: 'Another layout, reviewed' })).toBeDisabled();
  expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('UTC');
  expect(screen.getByText(/scripts\/pack_ambr_station\.py/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();

  confirmClock();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await settle();

  expect(sent().get('file')).toBe(file);
  expect(sent().get('file_kind')).toBe('ambr250_station');
  expect(sent().get('timezone')).toBe('UTC');
  expect(sent().get('ambr_options')).toBeNull();
  expect(inferFileKind).not.toHaveBeenCalled();
});

it('asks again when the confirmed timezone changes', async () => {
  await choose('station.zip');
  confirmClock();

  fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
    target: { value: 'America/Los_Angeles' },
  });

  expect(
    screen.getByRole('checkbox', { name: 'The station clock reads America/Los_Angeles' })
  ).not.toBeChecked();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
});

it('sends the interval in the station options', async () => {
  await choose('station.zip');
  confirmClock();
  fireEvent.change(screen.getByRole('textbox', { name: 'Start' }), {
    target: { value: '2024-03-10T01:00' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'End' }), {
    target: { value: '2024-03-10T04:30:15.5' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await settle();

  expect(JSON.parse(sent().get('ambr_options') as string)).toEqual({
    interval: { start: '2024-03-10T01:00', end: '2024-03-10T04:30:15.5' },
  });
});

it.each([
  ['2024-03-10T04:00', '2024-03-10T04:00:00', 'End must be after Start.'],
  ['2024-03-10T04:00', '', 'Use YYYY-MM-DDTHH:MM, seconds optional, with no zone.'],
  [
    '2024-03-10T04:00',
    '2024-03-10T05:00Z',
    'Use YYYY-MM-DDTHH:MM, seconds optional, with no zone.',
  ],
])('refuses the interval %s to %s', async (start, end, issue) => {
  await choose('station.zip');
  confirmClock();
  fireEvent.change(screen.getByRole('textbox', { name: 'Start' }), { target: { value: start } });
  fireEvent.change(screen.getByRole('textbox', { name: 'End' }), { target: { value: end } });

  expect(screen.getByRole('textbox', { name: 'End' })).toHaveAccessibleDescription(issue);
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
});

it('names each refused channel with its reason', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  plainUpload.mockRejectedValue(
    new APIError(422, 'Unprocessable Entity', {
      detail: {
        code: 'ambr_channel_setpoint',
        message: '1 of 1 requested channels cannot be imported',
        refused_channels: [{ variable_key: 'pH SP (pH)', code: 'ambr_channel_setpoint' }],
      },
    })
  );
  await choose('station.zip');
  confirmClock();
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await settle();

  expect(
    screen.getByText(
      'Failed to upload station.zip: 1 of 1 requested channels cannot be imported. Refused: pH SP (pH): a setpoint, not a measurement.'
    )
  ).toBeInTheDocument();
});

it('does not offer the station for a CSV', async () => {
  await choose('data.csv');

  expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
    'Time-series measurements'
  );
  expect(screen.queryByRole('option', { name: 'ambr 250 station' })).toBeNull();
  expect(screen.queryByRole('checkbox')).toBeNull();
});
