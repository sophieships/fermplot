import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { type ApiFetchStub, refusal } from '@/__tests__/fetch-stub';
import { runListItemFixture } from '@/__tests__/fixtures/run';
import { metricFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import { STAGED_ID } from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import type { StationChannel } from '@/lib/api/endpoints/source-files';
import type { components } from '@/lib/api/generated/openapi';
import {
  expectStaged,
  FILE_KIND,
  READER_KEYS,
  STATION_CHANNELS,
  stagedFiles,
  stubUploadApi,
  TIMEZONE,
  UPLOAD,
  uploads,
} from '../../__tests__/upload-api';
import { press, readAs, renderUpload, selectFiles, uploadButton } from './file-upload-harness';

const RUN_ID = '44444444-4444-4444-8444-444444444444';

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

const CHANNEL_LIST = {
  id: STAGED_ID,
  station: 'B01',
  channels: [
    channel('pH (pH)', { default: true }),
    channel('Temperature (°C)', { default: true }),
    channel('DO (% air sat.)', { default: true }),
    channel('Feed#1 volume pumped (mL)', { code: 'ambr_channel_not_in_package' }),
    channel('Glucose (g/L)'),
    channel('pH SP (pH)', { role: 'Setpoint', code: 'ambr_channel_setpoint' }),
  ],
};

const KEY_LIST: components['schemas']['AssayReaderKeys'] = {
  schema_version: 1,
  id: STAGED_ID,
  reader: 'cedex_bio_ht',
  keys: [
    { key: 'GLU2B', unit: 'g/L' },
    { key: 'LAC2B', unit: 'g/L' },
    { key: 'NH3B', unit: null },
  ],
};

let api: ApiFetchStub;

async function openWith(name: string): Promise<File> {
  await renderUpload();
  const [file] = await selectFiles(new File(['report'], name));
  return file;
}

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => undefined);
  api = stubUploadApi();
  api.on('get', TIMEZONE, { timezone: 'Europe/Paris' });
});

describe('an ambr station ZIP', () => {
  function confirmClock(): void {
    fireEvent.click(screen.getByRole('checkbox', { name: 'The station clock reads UTC' }));
  }

  beforeEach(() => api.on('get', STATION_CHANNELS, CHANNEL_LIST));

  it('reads a ZIP as a station and holds the upload until its clock is confirmed', async () => {
    const file = await openWith('station.zip');

    expect(readAs()).toHaveDisplayValue('ambr 250 station');
    expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
    expect(screen.getByRole('option', { name: 'Another layout, reviewed' })).toBeDisabled();
    expect(screen.getByRole('combobox', { name: 'Data timezone' })).toHaveValue('UTC');
    expect(screen.getByText(/scripts\/pack_ambr_station\.py/)).toBeInTheDocument();
    expect(uploadButton()).toBeDisabled();

    confirmClock();
    await press('Upload');

    expectStaged(api, [file]);
    expect(api.lastRequest('get', STATION_CHANNELS).pathParams).toEqual({
      source_file_id: STAGED_ID,
    });
    expect(uploads(api)[0].get('file')).toBeNull();
    expect(uploads(api)[0].get('staged_file_id')).toBe(STAGED_ID);
    expect(uploads(api)[0].get('file_kind')).toBe('ambr250_station');
    expect(uploads(api)[0].get('timezone')).toBe('UTC');
    expect(api.requestsTo('post', FILE_KIND)).toEqual([]);
  });

  it('checks the default channels and disables each excluded one with its reason', async () => {
    await openWith('station.zip');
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
    await openWith('station.zip');
    confirmClock();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Glucose (g/L)' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Temperature (°C)' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Start' }), {
      target: { value: '2024-03-10T01:00' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'End' }), {
      target: { value: '2024-03-10T04:30:15.5' },
    });
    await press('Upload');

    expect(JSON.parse(uploads(api)[0].get('ambr_options') as string)).toEqual({
      channels: ['pH (pH)', 'DO (% air sat.)', 'Glucose (g/L)'],
      interval: { start: '2024-03-10T01:00', end: '2024-03-10T04:30:15.5' },
    });
  });

  it('disables the upload when every channel is unchecked', async () => {
    await openWith('station.zip');
    confirmClock();
    for (const name of ['pH (pH)', 'Temperature (°C)', 'DO (% air sat.)']) {
      fireEvent.click(screen.getByRole('checkbox', { name }));
    }

    expect(uploadButton()).toBeDisabled();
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
  ])('renders a package refusal of the channel read with its member', async (detail, text) => {
    api.on('get', STATION_CHANNELS, refusal(422, detail));
    await openWith('station.zip');
    confirmClock();

    expect(screen.getByText(text)).toBeInTheDocument();
    expect(screen.queryByRole('group', { name: 'Channels' })).toBeNull();
    expect(uploadButton()).toBeDisabled();
  });

  it('asks again when the confirmed timezone changes', async () => {
    await openWith('station.zip');
    confirmClock();

    fireEvent.change(screen.getByRole('combobox', { name: 'Data timezone' }), {
      target: { value: 'America/Los_Angeles' },
    });

    expect(
      screen.getByRole('checkbox', { name: 'The station clock reads America/Los_Angeles' })
    ).not.toBeChecked();
    expect(uploadButton()).toBeDisabled();
  });

  it.each([
    ['2024-03-10T04:00', '2024-03-10T04:00:00', 'End must be after Start.'],
    [
      '2024-03-10T04:00',
      '2024-03-10T05:00Z',
      'Use YYYY-MM-DDTHH:MM, seconds optional, with no zone.',
    ],
  ])('refuses the interval %s to %s', async (start, end, issue) => {
    await openWith('station.zip');
    confirmClock();
    fireEvent.change(screen.getByRole('textbox', { name: 'Start' }), {
      target: { value: start },
    });
    fireEvent.change(screen.getByRole('textbox', { name: 'End' }), { target: { value: end } });

    expect(screen.getByRole('textbox', { name: 'End' })).toHaveAccessibleDescription(issue);
    expect(uploadButton()).toBeDisabled();
  });

  it('names each refused channel with its reason and keeps the staged choice', async () => {
    api.on(
      'post',
      UPLOAD,
      refusal(422, {
        code: 'ambr_channel_setpoint',
        message: '1 of 1 requested channels cannot be imported',
        refused_channels: [{ variable_key: 'pH SP (pH)', code: 'ambr_channel_setpoint' }],
      })
    );
    await openWith('station.zip');
    confirmClock();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Glucose (g/L)' }));
    await press('Upload');

    expect(
      screen.getByText(
        'Failed to upload station.zip: 1 of 1 requested channels cannot be imported. Refused: pH SP (pH): a setpoint, not a measurement.'
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: 'Glucose (g/L)' })).toBeChecked();
    expect(stagedFiles(api)).toHaveLength(1);
  });
});

describe('an analyser report', () => {
  async function readWith(reader: string): Promise<void> {
    fireEvent.change(readAs(), { target: { value: reader } });
    await waitFor(() => expect(api.requestsTo('get', READER_KEYS)).toHaveLength(1));
    await waitFor(() => expect(screen.queryByText('Reading the file…')).toBeNull());
  }

  async function pickMetric(key: string, metric: string): Promise<void> {
    const user = userEvent.setup();
    await user.click(screen.getByRole('button', { name: `Metric for ${key}` }));
    await user.click(await screen.findByRole('option', { name: new RegExp(metric) }));
  }

  function notRead(key: string): void {
    fireEvent.click(screen.getByRole('checkbox', { name: `${key} not read` }));
  }

  beforeEach(() => {
    api.on('get', READER_KEYS, KEY_LIST);
    api.on('get', '/api/runs', {
      runs: [runListItemFixture({ id: RUN_ID, name: 'B01 fed-batch' })],
      total: 1,
      limit: 200,
      offset: 0,
    });
    api.on('get', '/api/metrics', {
      metrics: [metricFixture('glucose', 'Glucose'), metricFixture('lactate', 'Lactate')],
      total: 2,
      limit: 100,
      offset: 0,
    });
  });

  it('offers the two text readers for a .txt and preselects neither', async () => {
    await openWith('report.txt');

    expect(readAs()).toHaveDisplayValue('Choose how to read this file');
    expect(screen.getByRole('option', { name: 'Cedex Bio HT export' })).toBeEnabled();
    expect(screen.getByRole('option', { name: 'Vi-CELL XR report' })).toBeEnabled();
    expect(screen.getByRole('option', { name: 'Another layout, reviewed' })).toBeEnabled();
    expect(screen.queryByRole('option', { name: 'Specified schema' })).toBeNull();
    expect(screen.getByRole('option', { name: 'Time-series measurements' })).toBeDisabled();
    expect(screen.queryByRole('option', { name: 'NucleoView NC-200 report' })).toBeNull();
    expect(api.requestsTo('post', FILE_KIND)).toEqual([]);
    expect(stagedFiles(api)).toEqual([]);
  });

  it('stages the file once and lists the keys the reader finds with their units', async () => {
    const file = await openWith('report.txt');
    await readWith('cedex_bio_ht');

    expectStaged(api, [file]);
    const read = api.lastRequest('get', READER_KEYS);
    expect(read.pathParams).toEqual({ source_file_id: STAGED_ID });
    expect(read.query.get('reader')).toBe('cedex_bio_ht');
    const rows = screen.getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual([
      'GLU2B',
      'LAC2B',
      'NH3B',
    ]);
    expect(within(rows[0]).getByText('g/L')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Metric for NH3B' })).toBeInTheDocument();
  });

  it('holds the upload until every key has a choice and one maps to a metric', async () => {
    await openWith('report.txt');
    await readWith('cedex_bio_ht');

    expect(uploadButton()).toBeDisabled();
    expect(screen.getByText('Choose a metric or Not read for every key.')).toBeInTheDocument();
    notRead('GLU2B');
    notRead('LAC2B');
    notRead('NH3B');
    expect(uploadButton()).toBeDisabled();
    expect(screen.getByText('Map at least one key to a metric.')).toBeInTheDocument();

    await pickMetric('GLU2B', 'Glucose');

    expect(screen.getByRole('checkbox', { name: 'GLU2B not read' })).not.toBeChecked();
    expect(uploadButton()).toBeEnabled();
  });

  it('adds the results to the chosen run', async () => {
    await openWith('report.txt');
    await readWith('cedex_bio_ht');
    await pickMetric('GLU2B', 'Glucose');
    notRead('LAC2B');
    notRead('NH3B');
    fireEvent.change(screen.getByRole('combobox', { name: 'Add to run' }), {
      target: { value: RUN_ID },
    });
    await press('Upload');

    expect(uploads(api)[0].get('run_id')).toBe(RUN_ID);
    expect(uploads(api)[0].get('staged_file_id')).toBe(STAGED_ID);
  });
});
