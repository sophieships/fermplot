import { fireEvent, screen } from '@testing-library/react';
import { refusal } from '@/__tests__/fetch-stub';
import { unitFixture } from '@/lib/api/endpoints/__tests__/catalogue-fixtures';
import {
  inspectionOf,
  previewAccounting,
  previewOf,
} from '@/lib/api/endpoints/__tests__/source-file-fixtures';
import { PREVIEW_DIGEST } from '@/lib/api/endpoints/__tests__/source-profile-fixtures';
import type {
  LayoutProposal,
  PreviewSeries,
  SourceFileInspection,
} from '@/lib/api/endpoints/source-files';

export const STAGED = '11111111-1111-4111-8111-111111111111';
export const DAY_FIRST = {
  role: 'time',
  time: { kind: 'timestamp', format: 'dd.mm.yyyy hh:mm:ss' },
};

export const delimited = {
  id: STAGED,
  sha256: 'a'.repeat(64),
  layout_fingerprint: null,
  matches_limited: false,
  schema_version: 1,
  container: { kind: 'delimited', encoding: 'utf-8', delimiter: 'semicolon' },
  sheets: [],
  groups: [],
  channels: [],
  matches: [],
} satisfies Partial<SourceFileInspection>;

export const semicolon: SourceFileInspection & { proposal: LayoutProposal } = {
  ...delimited,
  header_row: 3,
  sample: [
    { row: 3, cells: ['Timestamp', 'pH'] },
    { row: 4, cells: ['01.11.2026 13:00:00', '7,01'] },
    { row: 5, cells: ['02.11.2026 13:10:00', '7,05'] },
  ],
  proposal: {
    evidence: {},
    fields: {
      grammar_version: 1,
      'container.kind': 'delimited',
      'container.delimiter': 'semicolon',
      'header.find': ['Timestamp', 'pH'],
      'number.decimal': ',',
      'columns.1': { role: 'value', time_column: 0 },
    },
    questions: [
      {
        id: 'q1',
        kind: 'date_order',
        columns: [0],
        per_column: true,
        evidence: [
          { row: 4, column: 0, text: '01.11.2026 13:00:00' },
          { row: 5, column: 0, text: '02.11.2026 13:10:00' },
        ],
        options: [
          {
            id: 'day_first',
            label: 'Day first',
            sets: { 'columns.0': DAY_FIRST },
            explains: null,
            table: null,
          },
          { id: 'month_first', label: 'Month first', sets: {}, explains: null, table: null },
        ],
      },
    ],
  },
  refusal: null,
};

export const readings = previewOf({
  series: [
    {
      channel: 'pH',
      column_position: 1,
      unit_symbol: null,
      record_count: 2,
      first: {
        row: 4,
        time_hours: 0,
        ts_utc: '2026-11-01T13:00:00Z',
        value_raw: '7,01',
        value: 7.01,
      },
      last: {
        row: 5,
        time_hours: 24.17,
        ts_utc: '2026-11-02T13:10:00Z',
        value_raw: '7,05',
        value: 7.05,
      },
      binding: null,
      ignore_reason: null,
      withheld: null,
    },
  ],
  accounting: previewAccounting(),
  preview_digest: PREVIEW_DIGEST,
});

export function chooseDayFirst() {
  return screen.findByRole('radio', { name: /^Day first/ }).then(fireEvent.click);
}

function twoReadings(channel: string, column: number, first: string, last: string): PreviewSeries {
  return {
    channel,
    column_position: column,
    unit_symbol: null,
    record_count: 2,
    first: {
      row: 2,
      time_hours: 0,
      ts_utc: '2026-11-01T13:00:00Z',
      value_raw: first,
      value: Number(first),
    },
    last: {
      row: 3,
      time_hours: 1,
      ts_utc: '2026-11-01T14:00:00Z',
      value_raw: last,
      value: Number(last),
    },
    binding: null,
    withheld: null,
    ignore_reason: null,
  };
}

/** The readings of a file with a pH and a DO column. */
export const twoChannels = previewOf({
  preview_digest: PREVIEW_DIGEST,
  series: [twoReadings('pH', 1, '7.01', '7.05'), twoReadings('DO', 2, '41.5', '40.2')],
});

export const twoChannelInspection = inspectionOf({
  sample: [{ row: 1, cells: ['Timestamp', 'pH', 'DO'] }],
  proposal: { evidence: {}, fields: { 'header.find': ['Timestamp', 'pH', 'DO'] }, questions: [] },
});

/** The refusal of a preview that holds more readings than one may show. */
export const overBound = refusal(413, {
  code: 'preview_bound_exceeded',
  message: 'Too many readings.',
  bound: 'records',
  limit: 300000,
  found: 300001,
});

export const METRIC = '/api/metrics/{code}';
export const GLUCOSE = {
  id: '88888888-8888-4888-8888-888888888888',
  code: 'glucose',
  name: 'Glucose',
};
export const GRAMS = { id: '22222222-2222-4222-8222-222222222222', symbol: 'g/L' };
export const MILLIGRAMS = { id: '33333333-3333-4333-8333-333333333333', symbol: 'mg/L' };
export const CONCENTRATIONS = [
  unitFixture({ ...GRAMS, name: 'grams per liter', unit_type: 'mass', base_unit_id: null }),
  unitFixture({
    ...MILLIGRAMS,
    name: 'milligrams per liter',
    unit_type: 'mass',
    base_unit_id: GRAMS.id,
  }),
];
