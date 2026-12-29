import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ApiModuleMock } from '@/__tests__/api-module-mock';
import { createTestQueryClient } from '@/__tests__/query-client';
import { TestAuthProvider } from '@/__tests__/test-app';
import { STAGED_ID, stagedReceipt } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { StationChannel } from '@/lib/api/endpoints/source-files';
import { APIError } from '@/lib/api/errors';
import FileUpload from '../file-upload';

const getTimezone = vi.hoisted(() => vi.fn());
const inferFileKind = vi.hoisted(() => vi.fn());
const limits = vi.hoisted(() => vi.fn());
const plainUpload = vi.hoisted(() => vi.fn());
const stage = vi.hoisted(() => vi.fn());
const ambrChannels = vi.hoisted(() => vi.fn());

vi.mock(
  '@/lib/api/client',
  () =>
    ({ apiClient: { get: getTimezone, post: vi.fn() } }) satisfies ApiModuleMock<
      typeof import('@/lib/api/client')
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
      sourceFilesAPI: { stage, ambrChannels, inspect: vi.fn(), preview: vi.fn() },
    }) satisfies ApiModuleMock<typeof import('@/lib/api/endpoints/source-files')>
);

function channel(variable_key: string, patch: Partial<StationChannel> = {}): StationChannel {
  return {
    variable_key,
    name: variable_key,
    units: null,
    role: 'PresentValue',
    mode: 'Continuous',
    datatype: 'double',
    code: null,
    default: false,
    ...patch,
  };
}

const CHANNELS = [
  channel('pH (pH)', { default: true }),
  channel('Temperature (°C)', { default: true }),
  channel('DO (% air sat.)', { default: true }),
  channel('Feed#1 volume pumped (mL)', { code: 'ambr_channel_not_in_package' }),
  channel('Glucose (g/L)'),
  channel('pH SP (pH)', { role: 'Setpoint', code: 'ambr_channel_setpoint' }),
];

async function settle(): Promise<void> {
  await act(async () => {});
}

async function choose(name: string): Promise<File> {
  const file = new File(['PK'], name);
  render(<FileUpload scopeKey="user:workspace" />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={createTestQueryClient()}>
        <TestAuthProvider auth={{ scopeKey: 'user:workspace' }}>{children}</TestAuthProvider>
      </QueryClientProvider>
    ),
  });
  await settle();
  const input = document.getElementById('file-browse-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [file] } });
  for (let round = 0; round < 3; round += 1) await settle();
  return file;
}

function confirmClock(): void {
  fireEvent.click(screen.getByRole('checkbox', { name: 'The station clock reads UTC' }));
}

async function upload(): Promise<void> {
  fireEvent.click(screen.getByRole('button', { name: 'Upload' }));
  await settle();
}

function sent(): FormData {
  return plainUpload.mock.calls[0][0] as FormData;
}

function sentOptions(): unknown {
  return JSON.parse(sent().get('ambr_options') as string);
}

beforeEach(() => {
  vi.clearAllMocks();
  getTimezone.mockResolvedValue({ timezone: 'Europe/Paris' });
  inferFileKind.mockResolvedValue({ file_kind: 'timeseries' });
  limits.mockResolvedValue({
    accepted_extensions: ['.csv'],
    specified_schema_extensions: ['.csv', '.xlsx'],
    accepted_media_types: ['text/csv'],
    assay_readers: [],
    layout_profile_extensions: ['.csv', '.tsv', '.txt', '.xlsx'],
    layout_profile_max_bytes: 1024,
    layout_profile_media_types: [],
    max_file_size_bytes: 50 * 1024 * 1024,
    station_extensions: ['.zip'],
  });
  stage.mockResolvedValue(stagedReceipt());
  ambrChannels.mockResolvedValue({ id: STAGED_ID, station: 'B01', channels: CHANNELS });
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
  await upload();

  expect(stage).toHaveBeenCalledWith(file, expect.any(String));
  expect(ambrChannels).toHaveBeenCalledWith(STAGED_ID, expect.anything());
  expect(sent().get('file')).toBeNull();
  expect(sent().get('staged_file_id')).toBe(STAGED_ID);
  expect(sent().get('file_kind')).toBe('ambr250_station');
  expect(sent().get('timezone')).toBe('UTC');
  expect(inferFileKind).not.toHaveBeenCalled();
});

it('checks the default channels and disables each excluded one with its reason', async () => {
  await choose('station.zip');
  await screen.findByRole('group', { name: 'Channels' });

  for (const name of ['pH (pH)', 'Temperature (°C)', 'DO (% air sat.)']) {
    const box = screen.getByRole('checkbox', { name });
    expect(box).toBeChecked();
    expect(box).toBeEnabled();
  }
  expect(screen.getByRole('checkbox', { name: 'Glucose (g/L)' })).not.toBeChecked();
  expect(screen.getByRole('checkbox', { name: 'Glucose (g/L)' })).toBeEnabled();
  const setpoint = screen.getByRole('checkbox', { name: 'pH SP (pH)' });
  expect(setpoint).toBeDisabled();
  expect(setpoint).not.toBeChecked();
  expect(setpoint).toHaveAccessibleDescription('a setpoint, not a measurement');
  expect(screen.getByRole('checkbox', { name: 'Feed#1 volume pumped (mL)' })).toBeDisabled();
  expect(
    screen.getByRole('checkbox', { name: 'Feed#1 volume pumped (mL)' })
  ).toHaveAccessibleDescription('no history file in the ZIP');
});

it('sends the checked channels in list order with the interval', async () => {
  await choose('station.zip');
  confirmClock();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Glucose (g/L)' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Temperature (°C)' }));
  fireEvent.change(screen.getByRole('textbox', { name: 'Start' }), {
    target: { value: '2024-03-10T01:00' },
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'End' }), {
    target: { value: '2024-03-10T04:30:15.5' },
  });
  await upload();

  expect(sentOptions()).toEqual({
    channels: ['pH (pH)', 'DO (% air sat.)', 'Glucose (g/L)'],
    interval: { start: '2024-03-10T01:00', end: '2024-03-10T04:30:15.5' },
  });
});

it('sends the default channels and no interval when none is given', async () => {
  await choose('station.zip');
  confirmClock();
  await upload();

  expect(sentOptions()).toEqual({ channels: ['pH (pH)', 'Temperature (°C)', 'DO (% air sat.)'] });
});

it('disables the upload when every channel is unchecked', async () => {
  await choose('station.zip');
  confirmClock();
  for (const name of ['pH (pH)', 'Temperature (°C)', 'DO (% air sat.)']) {
    fireEvent.click(screen.getByRole('checkbox', { name }));
  }

  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  expect(screen.getByText('Choose at least one channel.')).toBeInTheDocument();
});

it.each([
  [
    {
      code: 'ambr_required_member_missing',
      message: "The station ZIP has no 'ExperimentData.csv'",
      basename: 'ExperimentData.csv',
    },
    "The station ZIP has no 'ExperimentData.csv'.",
  ],
  [
    {
      code: 'ambr_zip_invalid',
      message: 'The ZIP cannot be read',
      member: 'B01/pH.all.csv',
    },
    'The ZIP cannot be read: B01/pH.all.csv.',
  ],
])('renders a package refusal of the channel read with its member', async (detail, text) => {
  ambrChannels.mockRejectedValue(new APIError(422, 'Unprocessable Entity', { detail }));
  await choose('station.zip');
  confirmClock();

  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.queryByRole('group', { name: 'Channels' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
});

it.each([
  [503, 'Service Unavailable'],
  [429, 'Too Many Requests'],
])(
  'retries staging after HTTP %i and enables upload with the staged file',
  async (status, message) => {
    stage.mockRejectedValueOnce(new APIError(status, message));
    const file = await choose('station.zip');
    confirmClock();

    const alert = await screen.findByRole('alert');
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
    expect(stage).toHaveBeenCalledTimes(1);
    fireEvent.click(within(alert).getByRole('button', { name: 'Retry' }));

    await screen.findByRole('group', { name: 'Channels' });
    expect(screen.getByRole('button', { name: 'Upload' })).toBeEnabled();
    expect(stage).toHaveBeenCalledTimes(2);
    const key = stage.mock.calls[0][1];
    expect(key).toEqual(expect.any(String));
    expect(stage).toHaveBeenLastCalledWith(file, key);
    await upload();
    expect(sent().get('staged_file_id')).toBe(STAGED_ID);
  }
);

it('shows a final staging refusal without a retry', async () => {
  stage.mockRejectedValueOnce(
    new APIError(422, 'Unprocessable Entity', {
      detail: { code: 'ambr_zip_invalid', message: 'The ZIP cannot be read' },
    })
  );
  await choose('station.zip');
  confirmClock();

  const alert = await screen.findByRole('alert');
  expect(within(alert).queryByRole('button', { name: 'Retry' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled();
  expect(stage).toHaveBeenCalledTimes(1);
});

it('shows why the channel read failed and reads again on retry', async () => {
  ambrChannels.mockRejectedValueOnce(new Error('Channel read unavailable'));
  await choose('station.zip');
  confirmClock();

  expect(screen.getByText('Channel read unavailable')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('group', { name: 'Channels' })).toBeInTheDocument();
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

it('names each refused channel with its reason and keeps the staged choice', async () => {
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
  fireEvent.click(screen.getByRole('checkbox', { name: 'Glucose (g/L)' }));
  await upload();

  expect(
    screen.getByText(
      'Failed to upload station.zip: 1 of 1 requested channels cannot be imported. Refused: pH SP (pH): a setpoint, not a measurement.'
    )
  ).toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: 'Glucose (g/L)' })).toBeChecked();
  expect(stage).toHaveBeenCalledTimes(1);
});

it('does not offer the station for a CSV', async () => {
  await choose('data.csv');

  expect(screen.getByRole('combobox', { name: 'Read file as' })).toHaveDisplayValue(
    'Time-series measurements'
  );
  expect(screen.queryByRole('option', { name: 'ambr 250 station' })).toBeNull();
  expect(screen.queryByRole('checkbox')).toBeNull();
  expect(stage).not.toHaveBeenCalled();
});
